# Sam's Lab — Architecture and How It Works

A detailed technical description of the project, written so that it can be used as
resume and LinkedIn material.

How to use this document: read sections 3 to 13 to understand the system, then copy
section 14 into your resume and section 15 into LinkedIn. Both blocks are final text.
Fill only the bracketed placeholders.

Last reviewed: 2026-12-09 · Repository: `Saumya2600/Stock-Trading-Bot` · 311 commits

---

## 1. One-paragraph summary

Sam's Lab is an autonomous stock-research and paper-trading system. It scans the US
market for momentum, deep-value, earnings and unusual-volume setups, checks each
candidate with technical indicators and company fundamentals, scores every name with a
large language model, and then executes only the signals that clear a fixed grade
threshold on an Alpaca **paper** account. A React dashboard shows the reasoning behind
every pick, the live portfolio, the trade history, overnight earnings events, and a
separate Canadian research page with mechanical buy zones and intraday email alerts.
The whole system runs on free tiers only: GitHub Actions for scheduling and compute,
Render for the API, Vercel for the dashboard, Supabase for auth, Gemini for analysis,
Yahoo Finance for market data, and Resend for email.

---

## 2. The problem it solves

Most "AI stock bot" projects stop at a chat prompt. They are not auditable, they are
not reproducible, and they quietly fail. This project was built around four hard
constraints that shape almost every design decision:

| Constraint | Design response |
| --- | --- |
| **Zero budget.** Only free tiers are allowed. | No paid data vendor. No always-on paid server. Scheduling moved to GitHub Actions, not a paid cron. Caching everywhere. |
| **No fake numbers.** Model output must never invent a price. | Every price, target and stop has to be derivable from real bars. A deterministic liquidity gate runs before the model. A local, arithmetic-only fallback replaces the model when quota runs out. |
| **Must be auditable.** The user has to see why. | Every decision — including rejected names — is written to a JSON snapshot and rendered in the UI. Each pick stores the reasons, target, stop, risk level and bear/bull case. |
| **Must survive unreliable free infrastructure.** | Three-layer data fallback, idempotent scheduling guards, persisted benchmarks, a market calendar, and an alert state that only advances after a successful send. |

The result is a system that behaves like a small production service, not like a script.

---

## 3. High-level architecture

```
                      ┌──────────────────────────────────────────────┐
                      │            GitHub Actions (free)             │
                      │  research_bot.yml   trade_bot.yml            │
                      │  zone_watch.yml     reset_paper_account.yml  │
                      └───────┬───────────────────────────┬──────────┘
                              │ runs Python               │ commits JSON
                              ▼                           ▼
      ┌──────────────────────────────────┐     ┌─────────────────────────┐
      │  backend/ (Python 3.11)          │     │  data/*.json            │
      │  scanners → gate → indicators    │────►│  reports.json           │
      │  → fundamentals → Gemini grading │     │  app_state.json         │
      │  → Lumibot → Alpaca paper        │     │  canada.json            │
      │  zone_watch → Resend / Gmail     │     │  zone_alerts.json       │
      └──────────────────────────────────┘     └───────────┬─────────────┘
                                                           │ raw.githubusercontent
      ┌──────────────────────────────────┐                 │
      │  Render: FastAPI (free web svc)  │◄────────────────┘
      │  /reports /positions /performance│
      │  /research /longterm_picks …     │
      └───────────────┬──────────────────┘
                      │ HTTPS (optional live mode)
                      ▼
      ┌──────────────────────────────────────────────┐
      │  Vercel: React 19 + Vite dashboard           │
      │  7 routes · GSAP motion · TradingView modal  │
      │  Supabase auth + picks history               │
      └──────────────────────────────────────────────┘

      External: cron-job.org (free) → GitHub workflow_dispatch
                Alpaca paper · Yahoo Finance · Gemini · Finnhub · SEC · Resend
```

### Design principle: the repository is the database

There is no always-on database in the write path. The bot writes JSON snapshots
(`data/reports.json`, `data/app_state.json`, `data/canada.json`, `data/zone_alerts.json`,
`data/longterm_picks.json`, `data/overnight_analysis.json`), and a workflow step commits
them to `main`. That single choice gives four properties at once:

1. **Persistence for free.** Render's free disk is ephemeral, so nothing durable can live
   there. Git history is durable.
2. **A complete audit trail.** Every run is a commit. You can diff what the bot believed
   yesterday against what it believes today.
3. **Decoupling.** The dashboard can read the same data from three places: the committed
   files, the committed files served by Render, or Render's live endpoints.
4. **No write contention between frontend and backend.** The frontend is read-only. Only
   the bot writes, and only through a serialised GitHub Actions concurrency group.

The trade-off is honest and documented: JSON in git is not a database. Writes are whole
files, there is no transaction, and two workflows can disagree. The project controls
this with a shared concurrency group and commit guards rather than pretending it is
something it is not.

---

## 4. Repository layout

| Path | Purpose |
| --- | --- |
| `backend/research.py` | The research engine: candidate discovery, liquidity gate, indicators, Gemini grading, key rotation, local fallback, scheduler loop. |
| `backend/strategy.py` | `DeepResearchBot`, a Lumibot strategy: entry rules, position sizing, exits, stop coverage, benchmark seeding. |
| `backend/data.py` | Market data adapters: Alpaca bars with pagination, ApeWisdom Reddit trending, 52-week lows, yfinance/FMP fundamentals with a 48-hour cache, RVOL breakouts, news sentiment. |
| `backend/canada.py` | Canadian snapshot: 25 TSX equities + 18 TSX/TSXV ETFs, mechanical buy levels, long-term read, plain-sentence picks. No model calls. |
| `backend/zone_watch.py` | Intraday buy-zone watcher and alert sender (Resend, Gmail fallback). |
| `backend/server.py` | FastAPI app: reports, state, positions, performance, research status, long-term picks, overnight analysis. |
| `backend/main.py` | Process entry: starts uvicorn, optionally starts the in-process research scheduler and the Lumibot loop. |
| `backend/state.py` | In-memory global state plus load/save helpers for `data/` that mirror JSON into `frontend/public/`. |
| `backend/utils.py` | Market calendar (NYSE holidays, early closes), trading-window checks, pandas indicator helpers, safe printing. |
| `backend/overnight_analysis.py` | Read-only overnight earnings events from Finnhub + SEC EDGAR + Alpaca snapshots. |
| `backend/longterm.py` | Long-horizon picks and macro regime (yields, VIX, yield curve) refreshed from free Yahoo data. |
| `backend/run_*.py` | Thin entry points used by the workflows (`run_research.py`, `run_trades.py`, `run_canada.py`, `run_overnight.py`). |
| `frontend/` | React 19 + Vite dashboard. |
| `.github/workflows/` | The four scheduled jobs. |
| `docs/` | Deployment guides. |
| `tools/` | Manual diagnostics (market open check, Alpaca check, trade input dump). |
| `data/` | Committed runtime state JSON, deliberately tracked; mirrored into `frontend/public/` for the static dashboard. |

---

## 5. The research pipeline (US)

`backend/research.py::run_research_cycle` is the core. It runs in this order, and every
stage can reject a name before it costs a Gemini call.

### Stage 1 — Multi-source candidate discovery

Five independent scanners feed one symbol pool:

| Scanner | Source | What it finds |
| --- | --- | --- |
| Social momentum | ApeWisdom API (Reddit mention counts, >10 mentions, alphabetic tickers) | Retail attention spikes |
| Deep value | Alpaca 400-day bars over a ~70-name universe | Names trading within 3% of their 52-week low |
| Post-earnings drift | Finnhub earnings surprises | Beats that the market has not fully priced |
| Pre-catalyst | Finnhub earnings calendar | Upcoming reports in the next few days |
| Volume breakout | Alpaca bars + unusual relative volume | New 52-week highs on abnormal volume |

Each scanner result is merged into `target_meta`, which keeps the symbol's name, its
source tags and whether it came from the value scan. A symbol flagged by two or more
scanners keeps both tags (`"eps_beat + rvol_breakout"`), which later gives it priority.

Scanners are cached per day (`reddit_cache.json`, `low_cache.json`) so a repeated run
does not re-hit the same free endpoints.

### Stage 2 — The liquidity gate (the anti-hallucination guard)

Trending lists are full of shells, micro-caps and tickers with no usable history. This
stage, added after the model was caught grading an all-zero technical block as 90/100,
rejects a symbol unless it has all of the following, measured from its own daily bars:

- **Price ≥ $5.00** — below that is a shell, not a trade.
- **Average daily dollar volume ≥ $5,000,000** over 20 sessions.
- **At least 21 bars of history** — enough for SMA21, RSI14 and MACD.

The gate logs every rejection with the reason and the measured value
(`REJECTED: XYZ: $3.10`), so the exclusion is visible, not silent.

### Stage 3 — Batched data collection

Qualified names are fetched in chunks of 100 through Alpaca:

- **Daily bars**, 120-day window, with **page-token following**. Alpaca returns one page
  across the whole batch, so a single request silently truncates the tail; following
  `next_page_token` is mandatory. 429 responses retry with linear backoff.
- **Snapshots** for the latest trade price and previous daily close.

### Stage 4 — Technical indicators

Computed locally with pandas (`backend/utils.py`), not bought from a vendor:

| Indicator | Window | Use |
| --- | --- | --- |
| SMA fast / slow | 9 / 21 | Golden cross / death cross detection, signal label |
| RSI | 14 | Overbought / oversold context |
| MACD + histogram | 12 / 26 / 9 | Momentum direction |
| ATR | 14 | Volatility-sized stops |
| Bollinger Bands | 20, 2σ | Breakout context |
| Volume trend | 5-day mean | Participation check |

If any required indicator is missing or zero, the symbol is **dropped before the model
call**. This is the same guard as the liquidity gate, applied at the point of use.

### Stage 5 — Fundamentals and news

- Fundamentals: **yfinance first**, FMP as fallback, cached 48 hours per symbol
  (`fmp_cache.json`). Fields: sector, industry, P/E, PEG, debt/equity, business summary.
- Headlines: Alpaca news API, 8 per symbol.
- Sentiment: Finnhub news sentiment (bullish/bearish percentages).

### Stage 6 — Model grading with graceful degradation

`get_gemini_analysis` sends a structured prompt that demands a single JSON object with
`grade` (0–100), `reasoning`, `entry_price`, `target_price`, `stop_loss`, support,
resistance, `risk_level`, catalysts, bull case and bear case. The prompt forces the model
to state P/E, PEG, debt/equity and sector and explain their impact.

Production hardening around the model call:

- **Multi-key rotation.** Up to three Gemini keys (`RESEARCH_GEMINI_KEY`, then
  `GOOGLE_API_KEY`, `GOOGLE_API_KEY_FALLBACK`). A 429/quota error switches key and
  retries; when all keys are exhausted, the cycle stops calling the model and falls back.
- **Model discovery.** The client lists available models and picks the best available
  Flash model instead of hard-coding a name that may be retired.
- **Output sanitation.** Markdown fences are stripped before `json.loads`.
- **Hallucination clamp.** If the model's entry price differs from the real market price
  by more than 3× in either direction, it is reset to the real price.
- **Retries.** JSON decode errors retry with exponential backoff; 5xx/timeout errors wait
  5 s then 10 s.
- **Deterministic fallback.** `local_fallback_analysis` scores a name from arithmetic
  only: P/E, leverage, SMA relationship, RSI band, and keyword sentiment in headlines.
  It cannot invent a target because targets are derived from the live price and ATR.
- **Pacing.** A 3-second delay between calls protects the free per-minute quota.

### Stage 7 — Report writing, signals and history

The cycle builds up to **8 targets**, preferring multi-signal names, then replaces
`reports.json` atomically in behaviour (clear → update → save). Each report carries the
price, grade, reasoning, entry/target/stop, support/resistance, risk level, catalysts,
both cases, the price history bars used and a pick-type label
(`MOMENTUM`, `BREAKOUT`, `DEEP VALUE`, `EARNINGS PLAY`).

The same cycle writes `latest_signals` (BUY on golden cross / SELL on death cross) and
upserts the day's picks to a Supabase `research_picks` table on
`(symbol, run_date)` — an idempotent upsert, so a re-run corrects the day rather than
duplicating it.

---

## 6. Execution layer

`backend/strategy.py` defines `DeepResearchBot`, a Lumibot strategy that runs either as a
long-lived loop (Render mode) or as a **single cycle** (`one_shot`) inside a GitHub
Action.

### Guardrails, in the order they apply

1. **Market must be open.** `utils.is_market_open()` uses a real NYSE calendar, not just
   weekday checks: ten full-day closures with observed-date shifting (including Good
   Friday via the Gregorian computus, and Juneteenth) plus 13:00 early closes. A holiday
   also suppresses the research cycle.
2. **Benchmark must be seeded.** Portfolio value and the SPY price are seeded once and
   persisted. The code refuses to trade if either is missing, because half a benchmark
   makes every alpha number fiction. Seeding is persisted immediately, otherwise every
   restart would quietly turn "since inception" into "since last boot".
3. **Market regime brake.** `backend/market_regime.py` reads SPY daily closes from
   Alpaca's free data API and classifies the broad market before any buy order. **Bull**
   (SPY above its 200-day average and 50-day above 200-day): normal limits, 5% risk,
   up to 5 new buys per cycle. **Caution** (SPY below its 200-day average, or 50-day below
   200-day, or 10% or more off its one-year high): at most 3 open positions, 2.5% risk,
   1 new buy per cycle. **Bear** (SPY below its 200-day average and 50-day below 200-day):
   no new buys. A failed SPY lookup falls back to caution limits, never to unlimited
   buying. Exits, stops and the orphan sweep are never blocked by the brake.
4. **Position cap.** `MAX_OPEN_POSITIONS = 5`, tightened by the regime brake. New signals
   beyond the cap are logged and skipped, never force-liquidated.
5. **Grade threshold.** Only reports at or above the conviction threshold (≥55) are
   eligible.
6. **Price floor.** A name under $5 is never bought, even if an old report on disk still
   says otherwise.
7. **Sizing from buying power.** Paper accounts report negative cash after order-history
   replay, so sizing reads `buying_power` and caps each trade at the regime's risk share
   with a 50% haircut on available cash.
8. **Alias and duplicate control.** `GOOG`/`GOOGL` are treated as one underlying; a symbol
   already held or already traded this cycle is skipped, so a duplicate trigger cannot
   double-buy.
9. **Exit coverage.** Every held position is swept for its stop, including positions that
   dropped out of today's report set. Held positions are checked for exits before any buy
   logic, so a good grade never hides a stop or death cross. The stop comes from the report
   when present, otherwise 7% below the fill price.
10. **One executor only.** `TRADING_ENGINE` decides which host may submit orders
   (`actions` by default, `render` optional). Two engines seeing "no position yet" at
   09:35 is exactly how an accidental double-buy happens.

Fills are written to `trade_history` by the `on_filled_order` callback, with the grade,
signal and stop attached, so the dashboard shows the reasoning beside the fill.

### One-shot mode and honest failure

`run_trades.py` verifies Alpaca credentials before starting, then runs one Lumibot
cycle inside a 300-second timeout. Because Lumibot can swallow a broker start failure and
return normally, the runner treats an unseeded SPY benchmark as proof that
`on_trading_iteration` never ran, and exits non-zero. A green workflow therefore means
the strategy actually reached a trading iteration.

---

## 7. Canadian research and intraday alerts

The Canada page exists because a Canadian user wanted TSX and TSX/TSXV coverage that the
US paper account cannot trade. It is deliberately separated from the US pipeline.

### The snapshot (`backend/canada.py`)

- Universe: **25 TSX equities** (banks, energy, rails, consumer, tech, materials,
  telecom) and **18 TSX/TSXV ETFs** (XEQT first, then VFV, QQC, then the rest).
- Data: one batched 1-year daily download from Yahoo Finance via yfinance. Batched on
  purpose — a request per symbol earns HTTP 429.
- Cost: **zero model calls**, so Canadian coverage never competes for the Gemini quota.
- `tradable: false` on every row, and the UI labels each row *View only*. TSX listings
  cannot settle on an Alpaca paper account. US cross-listings (SHOP, RY, TD, CNQ, ENB,
  CP) are the tradable equivalent.

### Mechanical levels (structure, not prediction)

| Field | Formula |
| --- | --- |
| Buy zone | `SMA20 − 0.5·ATR` to `SMA20 + 0.3·ATR` |
| Stop | `min(20-day support − 0.25·ATR, zone_low − 0.75·ATR)` |
| Target 1 | 20-day resistance, or `price + 2·ATR` if resistance is below price |
| Target 2 | `price + 4·ATR` |
| Reward/risk | `(target1 − zone mid) / (zone mid − stop)` |

A four-state machine labels each name: `in_zone` (positive), `wait` (above the zone but
not stretched), `below_zone` (under the 20-day average), `stretched` (≥2 ATR above the
average — "chasing here is late").

### Two scores and two plain sentences

- **Entry score (0–100)**: state (+20 in zone, −25 stretched), reward/risk (+20 at ≥2,
  −10 below 1), RSI band (+10 neutral, −15 overbought).
- **Hold score (0–100)**: 50/200-day trend (±30/±15), one-year return (±15), volatility,
  drawdown, and MER (cost matters on a decades-long hold).

The summary panel does not show scores. It shows sentences built from the same numbers,
for example:

> Buy XEQT at $31.42 — inside its $31.10–$31.60 buy zone. Stop $30.85, first target $32.40.

or

> Wait on RY at $178.20 — already above the $172.40 buy zone. Buy only if it dips to
> $172.40–$174.10.

Rankings tie-break on one-year return, and the headline is generated from the actual
calls ("Nothing is a buy today — the best setups are still a wait").

### The watcher (`backend/zone_watch.py`)

Every few minutes during the Toronto session, the watcher:

1. Re-reads the zones from `data/canada.json` (the nightly snapshot decides *where* the
   zone is; the watcher only answers *is price inside it now?*).
2. Skips everything when the session is closed, keeping the previous quotes and entries
   rather than blanking the page.
3. Pulls **one batched 15-minute quote download** for all 43 names.
4. Writes `data/zone_alerts.json` with current quotes, in-zone entries, and a plain
   sentence per entry.
5. Emails newly entered names **once per ticker per ET day**.

Alert-delivery engineering:

- **Two channels, no hard dependency.** Resend HTTP API is primary
  (`RESEND_API_KEY` + `ALERT_EMAIL_TO`, optional `ALERT_EMAIL_FROM`); Gmail SMTP with an
  app password is the fallback. With neither configured, the watcher still succeeds: the
  alert lands in `data/zone_alerts.json`, the workflow log and the dashboard.
- **State advances only on success.** `notified` is written *after* a confirmed send.
  This fixed a real bug where one failed send marked a name as "already alerted", so the
  alert was swallowed for the rest of the day.
- **Diagnostics without log access.** The outcome is persisted inside `data/zone_alerts.json`
  as an `email` block — `sent`, `test sent`, `failed` with the provider error, or the
  missing setting (`ALERT_EMAIL_TO missing`, `no email credentials`, `session closed`,
  `nothing new in zone`). This makes the alert channel debuggable from a public file
  rather than from a token-gated Actions log.
- **Self-test path.** The workflow exposes `test_email`, which sends one message and
  exits, so the channel can be verified without waiting for a zone entry.

---

## 8. Reliability engineering (the part that is actually hard)

Free infrastructure fails in specific, repeatable ways. Each failure below produced a
code change, and the fix is documented in a comment next to it.

| Failure observed | Root cause | Fix |
| --- | --- | --- |
| Dashboard showed yesterday's picks | Render loaded reports at boot and never saw later commits | Server reads the committed JSON with a 60 s cache before falling back to memory |
| Research ran late or not at all | GitHub's scheduler is congested at `:00` and can drop runs for hours | Crons offset off `:00`; an external free scheduler (cron-job.org) dispatches the same workflows over the API with a fine-grained PAT |
| A busy scheduler left the market open unwatched | `zone_watch` had only its own cron | Added a `workflow_run` trigger on every trading-bot completion, plus a per-day alert state so extra runs cannot spam |
| The same day was graded twice | Two triggers fired the same slot | `run_research.py` refuses a cycle less than 3 hours after the last one unless `force` is set |
| Technicals were all zeros | Alpaca returns one bar when `start` is omitted, and `limit` is a page size across the batch | Always pass `start`, always follow `next_page_token`, retry 429 |
| Model gave confident nonsense | A model asked to grade an empty technical block still answers | Liquidity gate + indicator completeness check + deterministic fallback |
| Double-buy risk | Render and Actions could both trade | `TRADING_ENGINE` single-executor switch; `MAX_OPEN_POSITIONS`; per-cycle duplicate skip |
| Positions were never sold | Research rewrites reports, so a held name can vanish | Exit sweep covers all held positions, with a default stop |
| Health check reported "down" while healthy | Uptime monitors probe with `HEAD`; a GET-only route answers 405 | Health route accepts `GET` and `HEAD` |
| 311 commits of JSON churn | `checked_at` changes every run | Commit guard: commit when the in-zone list or `notified` changes, or at most twice an hour |
| Silent successes that did nothing | Lumibot returns normally after a broker failure | Unseeded benchmark is treated as a failed cycle |

Cross-cutting patterns worth naming: **defensive reads** (three sources, newest wins),
**idempotent guards** (time-gap, per-day state, upsert on natural key), **serialised
writes** (one Actions concurrency group, no cancel-in-progress), **observable
degradation** (every fallback logs why), and **no secrets in code**.

---

## 9. API layer

`backend/server.py` is a FastAPI app on Render. It is intentionally thin.

| Endpoint | Returns |
| --- | --- |
| `GET/HEAD /` | Health and identity |
| `GET /reports.json`, `/research` | Committed research snapshot (60 s cache), then memory |
| `GET /app_state.json` | Committed portfolio state and trade history |
| `GET /signals` | Latest technical signals |
| `GET /research_status` | Last run, market open, seconds to open, symbol count |
| `GET /positions` | Live Alpaca paper positions joined with research grades and stops |
| `GET /performance` | ROI, SPY ROI, alpha inputs, trade count |
| `GET /trade_history` | Last 20 fills, newest first |
| `GET /longterm_picks`, `POST /trigger_longterm` | Long-horizon picks and macro regime |
| `GET /overnight_analysis`, `/status`, `POST /refresh` | Overnight earnings events |
| `POST /trigger_research`, `/clear_research`, `/clear_history` | Manual maintenance |
| `POST /scheduled/trigger_research` | Token-protected trigger for an external scheduler |

Details that matter:

- A middleware sets `no-store` on every response, so a CDN or browser cannot cache a
  stale portfolio.
- The committed-JSON cache is 60 seconds — long enough to protect the free Render
  instance and raw.githubusercontent.com, short enough that a new commit appears quickly.
- The scheduled trigger uses `hmac.compare_digest` against an env token; no token
  configured returns 503 rather than accepting anyone.
- Positions are enriched with the research grade, risk level and stop, so the UI can show
  *why* a holding is held.

---

## 10. Frontend architecture

React 19 + Vite, Tailwind CSS 4, React Router 7, GSAP with `@gsap/react`, Recharts,
lucide-react, Supabase JS, and a lazily loaded TradingView widget.

### Routes

`/` Intelligence Hub · `/search` · `/reports` Deep Research · `/canada` · `/overnight`
· `/market` · `/history` (trades and picks tabs). A legacy `/picks` URL redirects rather
than 404s.

### Data fetching and the three-source rule

`AppContext` is the single data layer. It supports two modes:

- **Static mode** (no `VITE_API_BASE_URL`, or a `raw.githubusercontent.com` base): fetch
  `/reports.json`, `/app_state.json`, `/longterm_picks.json` directly.
- **Live mode** (Render base URL): fetch `/reports.json`, `/app_state.json`,
  `/longterm_picks.json`, `/signals`, `/research`, `/performance`,
  `/positions`, `/research_status`, `/trade_history` in one `Promise.all`.

Snapshots that only change a couple of times a day are polled on a **separate 5-minute
clock** with a module-level cache; live portfolio data polls faster. A manual refresh
bypasses the cache. This keeps a 5-second UI feeling fresh without hammering free
endpoints.

### Motion and accessibility

- All animation goes through one GSAP setup and is gated on `prefers-reduced-motion`.
  Page roots never animate from opacity 0, so a throttled tab cannot render a blank
  screen. `?motion=full` and `?motion=reduce` force either path for testing.
- The detail modal traps focus, restores it on close, closes on Escape, and locks body
  scroll. The nav is keyboard operable and has a skip link. A single travelling
  highlight replaces per-item background swaps.
- The TradingView chart is `React.lazy` — it is roughly half the bundle and only exists
  inside the modal — with a skeleton fallback.
- Auth is a gate component around the provider, so unauthenticated visitors never mount
  the data layer.

---

## 11. Cost model (free tiers only)

| Service | Free allowance used | Role |
| --- | --- | --- |
| GitHub Actions | 2,000 min/month private, unlimited public | Scheduler, research, trading, zone watch |
| Render Web Service | Free instance | FastAPI |
| Vercel Hobby | Free | Dashboard hosting |
| Supabase | Free project | Auth and picks history |
| Google Gemini | Free tier | Grading (US only) |
| Alpaca | Paper account | Order execution and US market data |
| Yahoo Finance (yfinance) | Free | Canada bars, macro, fundamentals fallback |
| Finnhub | Free tier | Earnings calendar, surprises, sentiment |
| SEC EDGAR | Free, rate-limited by User-Agent | Filing links |
| Resend | 100 emails/day | Zone alerts |
| cron-job.org | Free | Reliable dispatch when GitHub cron drops |

Design choices that keep it at zero: no paid data vendor, no paid cron, no paid
database, model calls confined to the US cycle that already needs them, batched downloads
instead of per-symbol requests, and 48-hour fundamental caching.

---

## 12. Security and secrets

- Every credential lives in GitHub Actions secrets or Render environment variables.
  Nothing is committed; `.env` is ignored.
- The frontend gets only the Supabase **anon** key. No service-role key is shipped.
- The external scheduler uses a **fine-grained PAT** limited to one repository and one
  permission (`Actions: Read and write`). Success is `204 No Content`.
- The maintenance trigger compares a shared token with `hmac.compare_digest` (constant
  time) and fails closed when unset.
- Resend and Gmail credentials are read from the environment at send time; a missing key
  degrades to "alerts stay in JSON and the log", never a crash.
- The Gmail path requires an app password, and the README says explicitly: never the
  account password.

---

## 13. Scheduling

| Workflow | Trigger | Purpose |
| --- | --- | --- |
| `research_bot.yml` | `07 13` and `19 21` UTC, Mon–Fri; manual | Full research cycle, overnight analysis, Canada snapshot |
| `trade_bot.yml` | `*/5 13-21` UTC, Mon–Fri; manual | Paper execution cycle (exits outside market hours) |
| `zone_watch.yml` | `4,19,34,49 13-21` UTC, Mon–Fri; on every trading-bot completion; manual | CAD quotes, zone alerts, email |
| `reset_paper_account.yml` | Manual only | Close all positions, reset tracked metrics |

All four share `concurrency: stock-bot-data-sync` with `cancel-in-progress: false`, so
two jobs never rewrite `reports.json` or `zone_alerts.json` at the same time. Cron times
are chosen to land inside the right ET hours in both DST seasons and are offset from
`:00` because GitHub's scheduler is most congested on the hour.

---

## 14. Resume blocks — copy and paste

Two versions below. Pick one and paste it as it is.

**Fill these in before you send it:** `[Your Name]`, `[Month Year]`, and the project
name you want to use. Everything else is already true and needs no editing.

### Version A — full project entry (recommended)

```
Autonomous Paper-Trading Bot — personal project                  [Month Year] – Present
Python · FastAPI · React 19 · Alpaca API · Google Gemini · Supabase · GitHub Actions
```

- Built an end-to-end trading research system that scans the US market from five signal
  sources, grades each candidate, places qualifying trades on an Alpaca paper account,
  and shows every decision and every rejection in a React dashboard.
- Replaced an always-on server with a committed-JSON data layer and a three-source
  fallback, so the dashboard stays correct when the free backend sleeps, at $0/month.
- Stopped a language model from inventing prices: added a deterministic pre-filter,
  output validation, price clamping to real market data and an arithmetic fallback, so
  no unverified number can reach an order.
- Fixed dropped scheduled runs on free CI with a run-after-run trigger, off-hour
  schedules, idempotent time guards and a token-gated external dispatcher, so a cycle
  never runs twice and never silently stops.
- Shipped a Canadian research module (25 equities, 18 ETFs) with mechanical ATR-based
  buy zones and once-per-day email alerts that write their own delivery diagnostics.

### Version B — two bullets (use when space is tight)

- Built a $0-cost autonomous paper-trading platform (Python, FastAPI, React, Alpaca,
  Gemini) with a five-scanner discovery pipeline, an LLM grading step and a
  committed-JSON data layer that survives a sleeping free-tier backend.
- Hardened the unreliable parts of a free stack: price clamping and an arithmetic
  fallback for model output, `workflow_run` chaining and an external dispatcher for
  dropped crons, and a single-executor lock so the same trade is never placed twice.

### Keywords line (for the skills section or an ATS)

Python, FastAPI, REST APIs, React, Vite, Tailwind, pandas, Alpaca API, Google Gemini,
prompt engineering, output validation, retry and fallback design, GitHub Actions, CI/CD,
Supabase, Render, Vercel, Resend, JSON state management, paper trading.

### Interview one-liner

> "The bot is the easy part. The work was the guard rails: what the system does when the
> model is wrong, the backend is asleep, and the scheduler drops the job."

### Numbers that are true

43 Canadian instruments (25 equities, 18 ETFs) · 5 discovery scanners · up to 8 graded
targets per cycle · 4 scheduled workflows · 18 API endpoints · 7 dashboard routes ·
311 commits (say "300+ commits" so the number stays correct) · $0 monthly cost.

Do **not** quote returns, win rate or "alpha" unless you export the real figure from
`app_state.json` and the paper account. The system tracks ROI against SPY since
inception, so the number exists — use the real one or use none.

---

## 15. LinkedIn — copy and paste

### Headline options (LinkedIn allows 220 characters)

1. `Backend engineer who makes free-tier systems behave like production | Python, FastAPI, React | Built an autonomous paper-trading bot`
2. `Full-stack developer | Python · React · FastAPI | I built a $0-cost AI trading research platform end to end`

### Short post (best for reach)

Put the repo link in the **first comment**, not in the post. Links in the post body cut
reach.

> I built a stock trading bot that has never cost me one dollar.
>
> It scans the US market from five signal sources, throws out the junk, computes
> technical indicators, and asks a language model to grade what is left. Names that pass
> go to a paper account on Alpaca. Every decision — and every rejection — shows up in a
> dashboard with the reason attached.
>
> The trading was the easy part. The hard part was trust:
>
> → Free CI silently drops scheduled jobs. I chain one workflow off another and added an
> outside dispatcher that pings the API.
> → Free backends sleep. The app reads a committed JSON snapshot first and falls back in
> three steps, so the page is never blank.
> → Language models invent prices. I clamp every number to real market data and fall back
> to arithmetic, so a made-up price cannot reach an order.
> → Alerts must not repeat. The alert state only advances after a confirmed send.
>
> 43 Canadian instruments. 5 scanners. 18 API endpoints. 300+ commits. $0 per month.
>
> It is paper money only, and the bot measures itself against SPY, so I cannot flatter
> myself with a good number.
>
> What would you harden first: the data layer or the model output?
>
> #Python #FinTech #SystemDesign #LLM #SideProject

### Long post (technical audience)

> **Autonomous paper-trading bot with an auditable AI research pipeline**
>
> I built a full-stack trading research system that runs on free infrastructure only. It
> scans the US market from five independent signal sources, filters candidates through a
> liquidity gate, computes technical indicators locally, and grades each name with an LLM
> before executing qualifying signals on an Alpaca paper account. Every decision — and
> every rejection — is written to a committed JSON snapshot and rendered in a React
> dashboard.
>
> The hard part was not the model call. It was making a free-tier system behave like a
> production service: a three-source data fallback so a sleeping backend never shows
> stale picks, a `workflow_run` trigger chain because GitHub's scheduler silently drops
> crons, per-day alert state that only advances after a confirmed email send, a real NYSE
> holiday calendar, single-executor locking to prevent double buys, and a deterministic
> fallback that keeps invented prices out of the output.
>
> Stack: Python, FastAPI, Lumibot, Alpaca, Gemini, pandas, React 19, Vite, Tailwind, GSAP,
> Supabase, GitHub Actions, Render, Vercel, Resend.
>
> #Python #FinTech #SystemDesign #LLM #SideProject

### Posting rules

- One post per project. Do not post the same text twice in a week.
- Say the cost is $0 only if it is still true. Right now it is.
- If you post a screenshot, show the dashboard, not a profit curve — the dashboard proves
  the system, a profit curve proves luck.
- Answer every comment, even "this is gambling". A short answer: "Paper account, no real
  money, and every pick is graded against SPY."

---

## 16. Known limitations

Stated plainly, because they are part of the design:

- **Paper only.** No real capital, no broker certification, no order routing beyond
  Alpaca's paper endpoint.
- **Canada is research-only.** TSX/TSXV listings cannot settle on the paper account, so
  those rows are view-only by construction.
- **JSON-in-git is not a database.** Whole-file writes, merge conflicts on rebase, and a
  5-minute window where two consumers can disagree. A real deployment would use Postgres
  with row-level writes.
- **Free data is delayed and imperfect.** Yahoo Finance can change field names; Alpaca's
  free plan has rate limits; Finnhub's free tier is narrow. Each adapter has a fallback,
  but the numbers are not institutional grade.
- **Model output is probabilistic.** The guard rails bound the damage; they do not make
  the grade a fact.
- **No automated test suite.** Verification is `py_compile`, workflow YAML parsing,
  forced dry runs and committed diagnostics. The next step would be pytest coverage for
  the gate, the level math and the alert state machine.
- **Render free instance sleeps.** The committed snapshot is the reason the dashboard
  still works when it does.
