import hmac
import json
import os
import sys
import time
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import threading
from datetime import datetime
import requests
import state
from config import ALPACA_API_KEY, ALPACA_SECRET_KEY, RESEARCH_TRIGGER_TOKEN
from utils import is_market_open, seconds_until_market_open
from research import run_research_cycle
from longterm import generate_longterm_picks, trigger_longterm_async, DEFAULT_PICKS_DATA
from overnight_analysis import run_overnight_refresh

# Initialize longterm picks if empty
state.load_longterm_picks()
if not state.longterm_data or not state.longterm_data.get("picks"):
    state.longterm_data = dict(DEFAULT_PICKS_DATA)
    state.save_longterm_picks()

api = FastAPI()
api.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@api.middleware("http")
async def disable_api_cache(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response

# Uptime monitors probe with HEAD, not GET. A GET-only route answers 405, which
# reads as "down" while the service is perfectly healthy.
@api.api_route("/", methods=["GET", "HEAD"])
def health_check():
    return {"status": "online", "message": "Autonomous Alpha Trading Bot API"}

# The GitHub workflow writes these files and commits them. This container is
# never redeployed for a data commit, so its checkout (and its memory) drifts.
# Reading the committed copy keeps the dashboard honest without a paid disk.
_DATA_SOURCE = os.getenv(
    "DATA_SOURCE_URL",
    "https://raw.githubusercontent.com/Saumya2600/Stock-Trading-Bot/main",
).rstrip("/")
if not _DATA_SOURCE.endswith("/data"):
    _DATA_SOURCE = f"{_DATA_SOURCE}/data"
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_DIR = os.path.join(_REPO_ROOT, "data")
_CACHE_TTL_SECONDS = 60
_remote_cache = {}


def _committed_json(filename):
    cached = _remote_cache.get(filename)
    now = time.time()
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    try:
        response = requests.get(f"{_DATA_SOURCE.rstrip('/')}/{filename}", timeout=5)
        if response.ok:
            data = response.json()
            _remote_cache[filename] = (now, data)
            return data
        print(f"[DATA] {filename}: HTTP {response.status_code} from data source")
    except Exception as error:
        print(f"[DATA] {filename}: {error}")

    # Last resort: the copy in this checkout, which a redeploy keeps fresh.
    try:
        local = os.path.join(_DATA_DIR, filename)
        with open(local, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception as error:
        print(f"[DATA] {filename}: local read failed: {error}")
    return None


@api.get("/app_state.json")
def get_app_state_json():
    """Same shape as the committed app_state.json, but live."""
    committed = _committed_json("app_state.json")
    if isinstance(committed, dict) and committed:
        return committed
    return {
        "trade_history": state.trade_history,
        "portfolio_performance": state.portfolio_performance,
    }


@api.get("/reports.json")
def get_reports_json():
    committed = _committed_json("reports.json")
    if isinstance(committed, dict) and committed:
        return committed
    return state.research_reports


@api.get("/signals")
def get_signals():
    return state.latest_signals

@api.get("/research")
def get_research():
    """Committed snapshot first.

    This process loads reports at boot and never sees the workflow's later
    commits, so serving ``state.research_reports`` shows yesterday's picks
    under today's run count. Read the same committed copy ``/reports.json``
    uses and only fall back to memory when that read fails.
    """
    committed = _committed_json("reports.json")
    if isinstance(committed, dict) and committed:
        return committed
    return state.research_reports

@api.get("/research_status")
def get_research_status():
    reports = get_research()
    symbol_keys = [key for key in reports.keys() if not key.startswith("_")]
    return {
        "last_run": reports.get("_last_run"),
        "market_open": is_market_open(),
        "next_market_open_sec": seconds_until_market_open(),
        "research_symbols": symbol_keys,
        "research_count": len(symbol_keys),
    }

@api.get("/longterm_picks")
def get_longterm_picks():
    if not state.longterm_data or not state.longterm_data.get("picks"):
        state.longterm_data = dict(DEFAULT_PICKS_DATA)
        state.save_longterm_picks()
    return state.longterm_data

@api.get("/overnight_analysis")
def get_overnight_analysis():
    return state.overnight_analysis

@api.get("/overnight_analysis/status")
def get_overnight_analysis_status():
    analysis = state.overnight_analysis
    return {
        "status": analysis.get("status", "idle"),
        "last_refresh": analysis.get("last_refresh"),
        "last_attempt": analysis.get("last_attempt"),
        "error": analysis.get("error"),
        "event_count": len(analysis.get("events", [])),
    }

@api.post("/overnight_analysis/refresh")
def trigger_overnight_analysis():
    threading.Thread(target=run_overnight_refresh, daemon=True).start()
    return {"status": "overnight refresh triggered", "timestamp": datetime.now().isoformat()}

@api.post("/trigger_longterm")
def trigger_longterm():
    trigger_longterm_async()
    return {"status": "longterm research triggered", "timestamp": datetime.now().isoformat()}

@api.post("/trigger_research")
def trigger_research(reason: str = "manual"):
    threading.Thread(
        target=run_research_cycle,
        kwargs={"force": True, "manual_reason": reason},
        daemon=True,
    ).start()
    return {"status": "research triggered", "timestamp": datetime.now().isoformat()}

@api.post("/scheduled/trigger_research")
def trigger_scheduled_research(
    x_research_trigger_token: str | None = Header(default=None),
):
    if not RESEARCH_TRIGGER_TOKEN:
        raise HTTPException(status_code=503, detail="Scheduled research trigger is not configured.")
    if not x_research_trigger_token or not hmac.compare_digest(
        x_research_trigger_token,
        RESEARCH_TRIGGER_TOKEN,
    ):
        raise HTTPException(status_code=401, detail="Invalid research trigger token.")
    return trigger_research(reason="cron_job_org")

class AskRequest(BaseModel):
    question: str


ASK_TOKEN = (os.getenv("ASK_TOKEN") or "").strip()
_explainer = None
_explainer_error = None


def _get_explainer():
    """Import tools/bot_explainer.py once, on first use."""
    global _explainer, _explainer_error
    if _explainer is not None or _explainer_error is not None:
        return _explainer
    try:
        tools_dir = os.path.join(_REPO_ROOT, "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import bot_explainer
        _explainer = bot_explainer
    except Exception as exc:
        _explainer_error = f"{type(exc).__name__}: {exc}"
        print(f"[ASK] explainer import failed: {_explainer_error}")
    return _explainer


@api.post("/ask")
async def ask_explainer(body: AskRequest, x_ask_token: str | None = Header(default=None)):
    """Read-only question about the bot and live market data.

    Uses the same read-only explainer as tools/bot_explainer.py. The research
    tools come from market-brief-agent over MCP (the public Render URL when
    RESEARCH_MCP_URL is set). The model only writes text; it cannot trade.
    Set ASK_TOKEN to require the X-Ask-Token header. Without it the route is open.
    """
    if ASK_TOKEN and (not x_ask_token or not hmac.compare_digest(x_ask_token, ASK_TOKEN)):
        raise HTTPException(status_code=401, detail="Invalid ask token.")
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question is empty.")
    if len(question) > 600:
        raise HTTPException(status_code=400, detail="question is too long. Keep it under 600 characters.")
    explainer = _get_explainer()
    if explainer is None:
        raise HTTPException(status_code=503, detail=f"explainer is not available: {_explainer_error}")
    try:
        answer = await explainer.run_agent(question)
    except Exception as exc:
        print(f"[ASK] failed: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=502, detail=f"explainer failed: {type(exc).__name__}: {exc}")
    if not answer:
        raise HTTPException(status_code=504, detail="no answer from explainer. Try again.")
    return {"question": question, "answer": answer}


@api.post("/clear_research")
def clear_research():
    keys = [key for key in state.research_reports.keys() if not key.startswith("_")]
    for key in keys:
        state.research_reports.pop(key, None)
    state.latest_signals.clear()
    state.research_reports["_last_run"] = datetime.now().isoformat()
    state.save_reports()
    return {"status": "research cleared", "cleared_symbols": len(keys), "timestamp": datetime.now().isoformat()}

@api.post("/clear_history")
def clear_history():
    state.trade_history.clear()
    state.portfolio_performance["trades_count"] = 0
    state.save_app_state()
    return {"status": "trade history cleared", "timestamp": datetime.now().isoformat()}

@api.get("/trade_history")
def get_trade_history():
    return {"history": state.trade_history[-20:][::-1]}

@api.get("/performance")
def get_performance():
    state.portfolio_performance["trades_count"] = max(state.portfolio_performance.get("trades_count", 0), len(state.trade_history))
    return state.portfolio_performance

@api.get("/positions")
def get_positions():
    try:
        if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
            return {"error": "Alpaca credentials missing", "positions": []}

        headers = {
            "Apca-Api-Key-Id": ALPACA_API_KEY,
            "Apca-Api-Secret-Key": ALPACA_SECRET_KEY,
        }
        account_response = requests.get(
            "https://paper-api.alpaca.markets/v2/account",
            headers=headers,
            timeout=10,
        )
        account_response.raise_for_status()
        account = account_response.json()

        positions_response = requests.get(
            "https://paper-api.alpaca.markets/v2/positions",
            headers=headers,
            timeout=10,
        )
        positions_response.raise_for_status()
        positions = positions_response.json()
        positions_data = []
        for position in positions:
            symbol = str(position.get("symbol", "")).strip()
            quantity = float(position.get("qty", 0) or 0)
            avg_price = float(position.get("avg_entry_price", 0) or 0)
            current_price = float(position.get("current_price", 0) or 0)
            invested = float(position.get("cost_basis", 0) or 0)
            current_value = float(position.get("market_value", 0) or 0)
            unrealized_pnl = float(position.get("unrealized_pl", 0) or 0)
            unrealized_pnl_pct = float(position.get("unrealized_plpc", 0) or 0) * 100
            research = state.research_reports.get(symbol, {})
            positions_data.append({
                "symbol": symbol,
                "name": str(research.get("name", symbol)),
                "quantity": quantity,
                "avg_price": float(round(avg_price, 2)),
                "current_price": float(round(current_price, 2)),
                "invested": float(round(invested, 2)),
                "current_value": float(round(current_value, 2)),
                "unrealized_pnl": float(round(unrealized_pnl, 2)),
                "unrealized_pnl_pct": float(round(unrealized_pnl_pct, 2)),
                "ai_grade": int(research.get("ai_grade", 50)),
                "risk_level": str(research.get("risk_level", "Medium")),
                "stop_loss": float(research.get("stop_loss")) if research.get("stop_loss") is not None else None,
            })
        return {
            "positions": positions_data,
            "total_invested": float(sum(p["invested"] for p in positions_data)),
            "total_value": float(account.get("portfolio_value", account.get("equity", 0)) or 0),
            "cash": float(account.get("cash", 0) or 0),
            "total_unrealized_pnl": float(sum(p["unrealized_pnl"] for p in positions_data)),
            "is_live_alpaca": True,
        }
    except requests.RequestException as exc:
        return {"error": f"Alpaca positions request failed: {exc}", "positions": []}
    except (TypeError, ValueError, KeyError) as exc:
        return {"error": f"Alpaca positions response invalid: {exc}", "positions": []}
