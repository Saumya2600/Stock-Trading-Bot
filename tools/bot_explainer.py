"""Bot explainer agent - read-only questions about Sam's paper-trading bot.

This agent lives in the trading bot repo. It explains the bot in plain words:
what it holds, what it graded, what the market regime allows, and why it did
or did not buy today.

It uses the same plain-Python agent pattern as market-brief-agent:
1. Describe the tools to the model (name, purpose, arguments).
2. Send the question + tool list to Gemini.
3. Gemini can answer directly, OR ask for a tool call.
4. This file runs the real Python function and sends the result back.
5. Gemini reads the result and calls another tool or writes the final answer.
6. Stop after MAX_STEPS so a confused model cannot run forever.

It also loads the read-only research tools from market-brief-agent over MCP
(quote, news, top movers, compare, fundamentals, technicals, sector rank,
research brief, watchlist snapshot, risk check). By default the MCP server
(market-brief-agent/mcp_server.py) is started as a subprocess. Set
RESEARCH_MCP_URL=https://market-brief-agent.onrender.com/mcp to use the public
HTTPS server instead (no local market-brief-agent folder needed). If the MCP
server is not reachable, the explainer still runs with its own bot tools.

Safety: every tool here is READ-ONLY. It reads data/*.json and the Alpaca
paper account (GET only). It cannot place orders, close positions, or change
any file.

Run it from the repo root (same as the other tools/ scripts):
    .venv\\Scripts\\python.exe tools\\bot_explainer.py
    .venv\\Scripts\\python.exe tools\\bot_explainer.py "Why did the bot not buy today?"
    .venv\\Scripts\\python.exe tools\\bot_explainer.py model=gemini-3.5-flash-lite "What does the bot hold?"
"""

import asyncio
import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import requests
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tools/ folder
import mcp_research  # noqa: E402  (MCP client helpers for market-brief-agent)

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
DATA = ROOT / "data"
sys.path.insert(0, str(BACKEND))

from config import (  # noqa: E402
    ALPACA_API_KEY,
    ALPACA_SECRET_KEY,
    GOOGLE_API_KEY,
    GOOGLE_API_KEY_FALLBACK,
    RESEARCH_GEMINI_KEY,
)
import market_regime  # noqa: E402
from utils import is_market_open  # noqa: E402

GEMINI_KEY = GOOGLE_API_KEY or RESEARCH_GEMINI_KEY or GOOGLE_API_KEY_FALLBACK

# Same values as backend/strategy.py. Keep them in sync when the bot changes.
MIN_GRADE = 55
MIN_TRADE_PRICE = 5.0
MAX_LONGTERM_PICK_AGE_DAYS = 14

# Model fallback chain. If one model is out of quota (HTTP 429) or stays busy (5xx),
# the agent moves to the next model in the list.
MODELS = ["gemini-helium", "gemini-3.8-flash", "gemini-3.5-flash-lite"]
MAX_STEPS = 6
MODEL_ATTEMPTS = 3
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")

SYSTEM_PROMPT = """You are a read-only explainer for Sam's paper-trading bot ("Sam's Lab").
Use the tools to get facts before you state anything. Never invent prices, positions, trades or grades.
You cannot place orders, close positions, change files or trigger workflows. If asked to trade or change something, say that you cannot.
Always quote the saved data's timestamp when you talk about "today".
When you explain why the bot did or did not buy, use the facts from explain_no_buy_today: regime limits, open positions vs the cap, picks with grade >= 55, price floor $5, and whether the market is open. Name the rule that blocks a buy. If the saved data shows no blocker, say that, and name what the tools cannot see: a trade cycle that has not run yet, the pump guard, duplicate skip, position size or cash.
You also have read-only research tools from market-brief-agent over MCP (for example get_quote, get_news, get_top_movers, compare_tickers, get_fundamentals, get_technicals, rank_sector, get_research_brief, get_watchlist_snapshot and check_risk). Use them for live market facts and for risk or concentration questions. A score is a data score, not a prediction and not a buy signal.
Keep it short. End with: "Not financial advice."
"""


# ---------------------------------------------------------------------------
# Tools: normal Python functions. Each one is small and read-only.
# ---------------------------------------------------------------------------

def _read_json(name):
    """Read a saved data file. On a cloud host, read the committed copy first.

    Render does not redeploy for data commits, so the local checkout can be
    stale. Set EXPLAINER_REMOTE_DATA=on (the bot render.yaml does) to read
    DATA_SOURCE_URL with a 60 second cache, then fall back to the local file.
    """
    remote = os.getenv("EXPLAINER_REMOTE_DATA", "").strip().lower() in ("1", "true", "yes", "on")
    if remote:
        source = (os.getenv("DATA_SOURCE_URL") or "https://raw.githubusercontent.com/Saumya2600/Stock-Trading-Bot/main").rstrip("/")
        if not source.endswith("/data"):
            source = f"{source}/data"
        cached = _REMOTE_DATA_CACHE.get(name)
        now = time.time()
        if cached and now - cached[0] < 60:
            return cached[1]
        try:
            res = requests.get(f"{source}/{name}", timeout=5)
            if res.ok:
                data = res.json()
                _REMOTE_DATA_CACHE[name] = (now, data)
                return data
            print(f"[DATA] {name}: HTTP {res.status_code} from data source")
        except Exception as exc:
            print(f"[DATA] {name}: remote read failed: {exc}")
    with open(DATA / name, encoding="utf-8") as fh:
        return json.load(fh)


_REMOTE_DATA_CACHE = {}


def _alpaca_headers():
    return {
        "APCA-API-KEY-ID": ALPACA_API_KEY or "",
        "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY or "",
    }


def _alpaca_get(path):
    res = requests.get(
        f"https://paper-api.alpaca.markets/v2/{path}",
        headers=_alpaca_headers(),
        timeout=10,
    )
    if not res.ok:
        raise RuntimeError(f"Alpaca paper API HTTP {res.status_code} for /{path}")
    return res.json()


def _clean_symbol(ticker):
    symbol = str(ticker or "").strip().upper()
    if not SYMBOL_RE.match(symbol):
        raise ValueError(f"bad ticker symbol: {ticker!r}")
    return symbol


def get_market_regime():
    """SPY trend -> bull / caution / bear / unknown, plus the buy limits the bot uses."""
    info = market_regime.fetch_market_regime()
    return {
        "regime": info.get("regime"),
        "reason": info.get("reason"),
        "spy_price": info.get("price"),
        "spy_sma50": info.get("sma_fast"),
        "spy_sma200": info.get("sma_slow"),
        "drawdown_pct": info.get("drawdown_pct"),
        "limits_for_bot": market_regime.limits_for(info.get("regime", "unknown")),
    }


def get_account_state():
    """Alpaca paper account summary and open positions (read-only GET)."""
    acct = _alpaca_get("account")
    positions = _alpaca_get("positions")
    rows = []
    for pos in positions:
        rows.append(
            {
                "symbol": pos.get("symbol"),
                "quantity": pos.get("qty"),
                "avg_entry_price": pos.get("avg_entry_price"),
                "current_price": pos.get("current_price"),
                "market_value": pos.get("market_value"),
                "unrealized_pl_pct": round(float(pos.get("unrealized_plpc") or 0) * 100, 2),
            }
        )
    return {
        "account_status": acct.get("status"),
        "portfolio_value": acct.get("portfolio_value"),
        "cash": acct.get("cash"),
        "buying_power": acct.get("buying_power"),
        "open_positions_count": len(rows),
        "open_positions": rows,
    }


def _report_rows(reports):
    """Turn saved reports into small rows with the buy rule results attached."""
    rows = []
    for symbol, rep in reports.items():
        if symbol.startswith("_") or not isinstance(rep, dict):
            continue
        try:
            grade = int(rep.get("ai_grade", rep.get("grade", 50)))
        except (TypeError, ValueError):
            grade = 50
        try:
            price = float(rep.get("price") or 0)
        except (TypeError, ValueError):
            price = 0.0
        rows.append(
            {
                "symbol": rep.get("symbol") or symbol,
                "grade": grade,
                "type": rep.get("type"),
                "price": price,
                "entry_price": rep.get("entry_price"),
                "target_price": rep.get("target_price"),
                "stop_loss": rep.get("stop_loss"),
                "risk_level": rep.get("risk_level"),
                "updated_at": rep.get("updated_at"),
                "reasoning": (rep.get("reasoning") or "")[:300] or None,
                "grade_ok": grade >= MIN_GRADE,
                "price_ok": price >= MIN_TRADE_PRICE,
            }
        )
    rows.sort(key=lambda row: row["grade"], reverse=True)
    return rows


def get_latest_reports():
    """Saved research picks from data/reports.json, sorted by grade."""
    reports = _read_json("reports.json")
    return {
        "last_run": reports.get("_last_run"),
        "rules": {"min_grade": MIN_GRADE, "min_price": MIN_TRADE_PRICE},
        "picks": _report_rows(reports),
    }


def get_pick_details(ticker):
    """Full saved research for one ticker, plus the long-term pick if one exists."""
    symbol = _clean_symbol(ticker)
    rep = _read_json("reports.json").get(symbol)
    detail = None
    if isinstance(rep, dict):
        funds = rep.get("fundamentals") or {}
        detail = {
            "symbol": rep.get("symbol") or symbol,
            "name": rep.get("name"),
            "type": rep.get("type"),
            "grade": rep.get("ai_grade"),
            "price": rep.get("price"),
            "entry_price": rep.get("entry_price"),
            "target_price": rep.get("target_price"),
            "stop_loss": rep.get("stop_loss"),
            "support_level": rep.get("support_level"),
            "resistance_level": rep.get("resistance_level"),
            "risk_level": rep.get("risk_level"),
            "key_catalysts": rep.get("key_catalysts"),
            "bull_case": rep.get("bull_case"),
            "bear_case": rep.get("bear_case"),
            "reasoning": rep.get("reasoning"),
            "updated_at": rep.get("updated_at"),
            "fundamentals": {
                "sector": funds.get("sector"),
                "industry": funds.get("industry"),
                "pe": funds.get("pe"),
                "peg": funds.get("peg"),
                "debt_to_equity": funds.get("debt_to_equity"),
                "description": (funds.get("description") or "")[:300] or None,
            },
        }
    longterm = None
    for pick in _read_json("longterm_picks.json").get("picks", []):
        if isinstance(pick, dict) and str(pick.get("symbol", "")).upper() == symbol:
            longterm = {
                "name": pick.get("name"),
                "price": pick.get("price"),
                "fair_value": pick.get("fair_value"),
                "upside_pct": pick.get("upside_pct"),
                "conviction_tier": pick.get("conviction_tier"),
                "market_sentiment": pick.get("market_sentiment"),
                "thesis": (pick.get("thesis") or "")[:400],
                "risks": pick.get("risks"),
            }
            break
    if not detail and not longterm:
        return {"error": f"no saved report or long-term pick for {symbol}"}
    return {"ticker": symbol, "research_report": detail, "longterm_pick": longterm}


def get_longterm_picks():
    """Saved long-term picks and macro regime from data/longterm_picks.json."""
    data = _read_json("longterm_picks.json")
    return {
        "last_updated": data.get("last_updated"),
        "macro_regime": data.get("macro_regime"),
        "picks": [
            {
                "symbol": pick.get("symbol"),
                "name": pick.get("name"),
                "price": pick.get("price"),
                "fair_value": pick.get("fair_value"),
                "upside_pct": pick.get("upside_pct"),
                "conviction_tier": pick.get("conviction_tier"),
                "market_sentiment": pick.get("market_sentiment"),
                "thesis": (pick.get("thesis") or "")[:300],
            }
            for pick in data.get("picks", [])
            if isinstance(pick, dict)
        ],
    }


def get_trade_history(limit=10):
    """Saved portfolio performance and recent fills from data/app_state.json."""
    count = max(1, min(int(limit or 10), 25))
    state_data = _read_json("app_state.json")
    trades = [t for t in state_data.get("trade_history", []) if isinstance(t, dict)]
    trades.sort(key=lambda t: t.get("timestamp") or "", reverse=True)
    return {
        "portfolio_performance": state_data.get("portfolio_performance"),
        "saved_trades_count": len(trades),
        "recent_trades": trades[:count],
    }


def _longterm_age_days(last_updated):
    if not last_updated:
        return None
    try:
        stamp = datetime.strptime(last_updated, "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None
    return round((datetime.now() - stamp).total_seconds() / 86400, 1)


def explain_no_buy_today():
    """Collect the facts that explain why the bot did or did not buy today."""
    now = datetime.now(timezone.utc)
    regime = get_market_regime()
    limits = regime["limits_for_bot"]

    try:
        acct = get_account_state()
        open_count = acct["open_positions_count"]
        positions_error = None
    except Exception as exc:
        open_count = None
        positions_error = f"{type(exc).__name__}: {exc}"

    reports = _read_json("reports.json")
    rows = _report_rows(reports)
    last_run = reports.get("_last_run")
    research_age_hours = None
    if last_run:
        try:
            run_time = datetime.fromisoformat(last_run)
            if run_time.tzinfo is None:
                run_time = run_time.replace(tzinfo=timezone.utc)
            research_age_hours = round((now - run_time).total_seconds() / 3600, 1)
        except ValueError:
            pass

    eligible = []
    rejected = []
    for row in rows:
        if row["grade_ok"] and row["price_ok"]:
            eligible.append(
                {"symbol": row["symbol"], "grade": row["grade"], "price": row["price"], "source": "research"}
            )
        else:
            reasons = []
            if not row["grade_ok"]:
                reasons.append(f"grade {row['grade']} < {MIN_GRADE}")
            if not row["price_ok"]:
                reasons.append(f"price ${row['price']} < ${MIN_TRADE_PRICE}")
            rejected.append(
                {
                    "symbol": row["symbol"],
                    "grade": row["grade"],
                    "price": row["price"],
                    "reason": "; ".join(reasons),
                }
            )

    # strategy.py also adds fresh long-term picks to the candidate list.
    pick_data = _read_json("longterm_picks.json")
    lt_age = _longterm_age_days(pick_data.get("last_updated"))
    lt_fresh = lt_age is not None and lt_age <= MAX_LONGTERM_PICK_AGE_DAYS
    research_symbols = {e["symbol"] for e in eligible}
    longterm_eligible = []
    if lt_fresh:
        for pick in pick_data.get("picks", []):
            if not isinstance(pick, dict):
                continue
            symbol = str(pick.get("symbol", "")).upper().strip()
            try:
                price = float(pick.get("price") or 0)
            except (TypeError, ValueError):
                continue
            if not symbol or price < MIN_TRADE_PRICE or symbol in research_symbols:
                continue
            match = re.search(r"(\d{1,3})\s*/\s*100", str(pick.get("market_sentiment", "")))
            grade = int(match.group(1)) if match else 70
            if grade >= MIN_GRADE:
                entry = {"symbol": symbol, "grade": grade, "price": price, "source": "longterm_pick"}
                longterm_eligible.append(entry)
                eligible.append(entry)

    market_open = is_market_open()
    blockers = []
    if not market_open:
        blockers.append("The US market is closed now. The bot only trades when the market is open.")
    if limits["max_new_buys"] <= 0:
        blockers.append(f"Regime {regime['regime']} allows {limits['max_new_buys']} new buys per cycle.")
    if open_count is not None and open_count >= limits["max_positions"]:
        blockers.append(
            f"Open positions {open_count} >= cap {limits['max_positions']} for regime {regime['regime']}."
        )
    if not eligible:
        blockers.append(f"No saved candidate passes grade >= {MIN_GRADE} and price >= ${MIN_TRADE_PRICE}.")

    trades = get_trade_history(limit=5)
    return {
        "as_of_utc": now.isoformat(timespec="seconds"),
        "market_open_now": market_open,
        "last_research_run": last_run,
        "research_age_hours": research_age_hours,
        "regime": {"name": regime["regime"], "reason": regime["reason"], "limits": limits},
        "open_positions_count": open_count,
        "positions_error": positions_error,
        "max_positions": limits["max_positions"],
        "new_buys_allowed_per_cycle": limits["max_new_buys"],
        "research_picks_eligible": [e for e in eligible if e["source"] == "research"],
        "longterm_picks_fresh": lt_fresh,
        "longterm_age_days": lt_age,
        "longterm_picks_eligible": longterm_eligible,
        "rejected_research_picks": rejected,
        "blockers_in_saved_data": blockers,
        "recent_saved_trades": trades["recent_trades"],
        "notes": [
            "Saved data only. A trade cycle may not have run yet today.",
            "Live checks in strategy.py are not visible here: duplicate alias skip, pump guard (grade under 70 and price more than 5% above the research price), position size and cash.",
        ],
    }


# Map the tool name the model uses -> the real Python function.
TOOLS = {
    "get_market_regime": get_market_regime,
    "get_account_state": get_account_state,
    "get_latest_reports": get_latest_reports,
    "get_pick_details": get_pick_details,
    "get_longterm_picks": get_longterm_picks,
    "get_trade_history": get_trade_history,
    "explain_no_buy_today": explain_no_buy_today,
}


# ---------------------------------------------------------------------------
# Tool descriptions: this is all Gemini sees when it decides what to call.
# ---------------------------------------------------------------------------

DECLARATIONS = [
    types.FunctionDeclaration(
        name="get_market_regime",
        description="Get the current US market regime (bull, caution, bear or unknown) from SPY, and the buy limits the trading bot uses.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="get_account_state",
        description="Get the Alpaca paper account summary and open positions (read-only).",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="get_latest_reports",
        description="Get the saved research picks, their grades, prices, targets, stops and reasoning, ranked by grade.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="get_pick_details",
        description="Get the full saved research for one ticker: grade, entry, target, stop, catalysts, bull and bear case, fundamentals, and the long-term pick if one exists.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "ticker": types.Schema(type=types.Type.STRING, description="Stock ticker, for example AMZN"),
            },
            required=["ticker"],
        ),
    ),
    types.FunctionDeclaration(
        name="get_longterm_picks",
        description="Get the saved long-term picks and the macro regime (rates, VIX, yield curve).",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="get_trade_history",
        description="Get the saved portfolio performance and recent trade history, newest first.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "limit": types.Schema(type=types.Type.INTEGER, description="How many recent trades, 1 to 25"),
            },
        ),
    ),
    types.FunctionDeclaration(
        name="explain_no_buy_today",
        description="Collect the facts that explain why the bot did or did not buy today: market open, regime limits, open positions, eligible and rejected picks, and saved blockers.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
]


# ---------------------------------------------------------------------------
# The agent loop (same shape as market-brief-agent/agent.py)
# ---------------------------------------------------------------------------

def _text_parts(response):
    """Collect only the text parts of a reply (a reply can mix text and tool calls)."""
    parts = []
    for candidate in response.candidates or []:
        content = candidate.content
        for part in (content.parts if content else []) or []:
            if getattr(part, "text", None):
                parts.append(part.text)
    return "\n".join(parts).strip()


async def call_model(client, contents, config, state):
    """Call Gemini. Retry busy errors on the same model, and move to the next model when one runs out of quota or stays busy."""
    attempt = 0
    models = state["models"]
    while True:
        model = models[state["index"]]
        try:
            return await client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except (genai_errors.APIError, httpx.TimeoutException) as exc:
            code = getattr(exc, "code", None)
            timed_out = isinstance(exc, httpx.TimeoutException)
            busy = timed_out or code in (500, 502, 503, 504)
            label = "timeout" if timed_out else f"HTTP {code}"
            if busy and attempt < MODEL_ATTEMPTS:
                attempt += 1
                wait = 2 ** attempt
                print(f"[model busy: {model} {label}] retry {attempt}/{MODEL_ATTEMPTS} in {wait}s...")
                await asyncio.sleep(wait)
                continue
            # Quota used up (429), model not found (404), or still busy after retries: try the next model.
            if not (busy or code in (404, 429)):
                raise
            if state["index"] + 1 >= len(models):
                raise
            state["index"] += 1
            attempt = 0
            print(f"[fallback: {model} failed ({label})] switching to {models[state['index']]}")


def execute_tool(name, args):
    """Run one tool and always return a dict, so the model gets a clear result."""
    func = TOOLS.get(name)
    if not func:
        return {"error": f"unknown tool: {name}"}
    try:
        return func(**(args or {}))
    except Exception as exc:  # tell the model about the error instead of crashing
        return {"error": f"{type(exc).__name__}: {exc}"}


def parse_args(argv):
    """Read an optional 'model=<name>' from the command line. Return (question, models)."""
    models = list(MODELS)
    words = []
    for word in argv:
        if word.startswith("model="):
            chosen = word.split("=", 1)[1].strip()
            if chosen:
                models = [chosen] + [m for m in MODELS if m != chosen]
        else:
            words.append(word)
    return " ".join(words).strip(), models


async def open_research_session(stack):
    """Open the market-brief-agent MCP server and return (session, research dict).

    Uses the public HTTPS server when RESEARCH_MCP_URL is set, otherwise starts
    the local market-brief-agent/mcp_server.py over stdio. research maps each
    MCP tool name to its Gemini declaration. Returns (None, {}) when the server
    is not found or cannot connect, so the bot tools still work.
    """
    try:
        session = await stack.enter_async_context(mcp_research.open_session())
        tools = (await session.list_tools()).tools
    except BaseException as exc:  # MCP task groups can raise ExceptionGroup
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        print(f"[research MCP off] {type(exc).__name__}: {exc}")
        return None, {}
    research = {}
    for tool in tools:
        if tool.name in TOOLS:  # keep the bot's own tool on a name clash
            continue
        research[tool.name] = types.FunctionDeclaration(
            name=tool.name,
            description=tool.description or "",
            parameters=mcp_research.gemini_schema(tool.inputSchema),
        )
    return session, research


async def call_research(session, name, args):
    """Call one research tool over MCP and always return a dict."""
    if session is None:
        return {"error": "research MCP server is not connected"}
    try:
        return mcp_research.tool_data(await session.call_tool(name, args))
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


async def run_agent(question, models=None):
    if not GEMINI_KEY:
        print("GOOGLE_API_KEY is not set in .env. Add your Gemini key.")
        return None

    # Stop a hung request after 30 seconds (the value is in milliseconds).
    client = genai.Client(
        api_key=GEMINI_KEY,
        http_options=types.HttpOptions(timeout=30_000),
    )

    async with contextlib.AsyncExitStack() as stack:
        session, research = await open_research_session(stack)
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(function_declarations=DECLARATIONS + list(research.values()))],
            temperature=0.2,
        )
        contents = [types.Content(role="user", parts=[types.Part.from_text(text=question)])]

        chain = list(models or MODELS)
        tool_names = list(TOOLS) + list(research)
        print(f"Models: {' -> '.join(chain)} | tools: {', '.join(tool_names)} | max steps: {MAX_STEPS}")
        print(f"Question: {question}\n")

        state = {"index": 0, "models": chain}  # index moves forward on fallback
        for step in range(1, MAX_STEPS + 1):
            response = await call_model(client, contents, config, state)
            calls = response.function_calls or []

            if not calls:
                answer = _text_parts(response)
                print(f"--- final answer (step {step}) ---\n{answer}")
                return answer

            contents.append(response.candidates[0].content)
            thought = _text_parts(response)
            if thought:
                print(f"[step {step}] model says: {thought[:200]}")

            tool_parts = []
            for call in calls:
                args = dict(call.args or {})
                print(f"[step {step}] tool call: {call.name}({json.dumps(args)})")
                if call.name in research:
                    result = await call_research(session, call.name, args)
                else:
                    result = execute_tool(call.name, args)
                print(f"[step {step}] tool result: {json.dumps(result, default=str)[:400]}")
                tool_parts.append(
                    types.Part.from_function_response(
                        name=call.name,
                        response={"result": result},
                    )
                )
            contents.append(types.Content(role="user", parts=tool_parts))

        print(f"Stopped: reached MAX_STEPS ({MAX_STEPS}) without a final answer.")
        return None


if __name__ == "__main__":
    default_question = "Why did the bot not buy today? Use the saved data."
    question, models = parse_args(sys.argv[1:])
    question = question or default_question
    started = datetime.now()
    asyncio.run(run_agent(question, models))
    print(f"\nDone in {(datetime.now() - started).total_seconds():.1f}s")
