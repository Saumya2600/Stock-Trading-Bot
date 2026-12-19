# 🚀 DEPLOYMENT GUIDE - Stock Suggester Bot

## 📋 Overview
Your trading bot can be deployed to various platforms. Since the bot needs **continuous execution** (trading during market hours), here are your options:

---

## 🔴 NOT RECOMMENDED: Vercel
**Why:** Vercel is for serverless functions (max 60s runtime). Your bot needs continuous process ❌
- Research cycle runs indefinitely
- Trading execution needs real-time polling
- Would need Cron triggers (limited to 5-minute intervals) ❌

---

## ✅ RECOMMENDED PLATFORMS

### **Option 1: Railway.app** (⭐ BEST FOR THIS)
- **Free/Paid:** $5-10/month
- **Perfect for:** Long-running Python processes
- **Setup:** 10 minutes

#### Steps:
1. Push your repo to GitHub
2. Go to [railway.app](https://railway.app)
3. Click "New → From GitHub repo"
4. Select your stock-suggester repo
5. Add environment variables in Railway dashboard:
   ```
   VITE_ALPACA_API_KEY=...
   VITE_ALPACA_SECRET_KEY=...
   GOOGLE_API_KEY=...
   GOOGLE_API_KEY_FALLBACK=...
   fmp=...
   ```
6. Create `Procfile` in root:
   ```
   worker: cd backend && python bot.py
   ```
7. Deploy! ✅

---

### **Option 2: Render.com**
- **Free/Paid:** Free tier available, $7+/month paid
- **Perfect for:** Reliable, simple deployment

#### Steps:
1. Go to [render.com](https://render.com)
2. "Create New" → "Web Service"
3. Connect GitHub repo
4. Configure:
   - **Runtime:** Python 3.11
   - **Root Directory:** repository root / blank
   - **Build Command:** `pip install -r backend/requirements.txt`
   - **Start Command:** `python backend/main.py`
   - Render blueprint: use `render.yaml` from repository root
5. Add env vars in dashboard
6. Deploy ✅

#### Free pre-market scheduling

The Render web service scheduler runs pre-market research from `8:30–8:45 AM
US/Eastern` and runs the close scan from `4:00–4:15 PM US/Eastern`. This uses the
existing free web service; no Render Cron Job is required.

GitHub Actions keeps both schedules as fallback. UptimeRobot can ping the Render
health URL to reduce free-tier sleep, but cannot guarantee scheduler execution after
service restarts. Confirm Render logs show `[SCHEDULER] Running pre_market research`.

#### cron-job.org pre-market trigger

For stronger timing without paying for a Render Cron Job:

1. In Render → **Environment**, add `RESEARCH_TRIGGER_TOKEN`.
2. Generate a long random token locally. Never paste it into chat or GitHub.
3. In cron-job.org, create a cronjob with:
   - URL: `https://YOUR-RENDER-SERVICE.onrender.com/scheduled/trigger_research`
   - Method: `POST`
   - Time zone: `America/New_York`
   - Schedule: weekdays at `08:30`
   - Header: `X-Research-Trigger-Token: YOUR_TOKEN`
4. Enable cronjob after Render redeploys.

The endpoint returns `401` for wrong token and `503` when Render has no token
configured. Existing `/trigger_research` remains available for dashboard manual
**Run Now**.

---

### **Option 3: Replit** 
- **Free/Paid:** Free with 1GB RAM, $7/month for better specs
- **Perfect for:** Development & testing

#### Steps:
1. Create new Replit from GitHub
2. Add secrets in Tools → Secrets
3. Create `run.sh`:
   ```bash
   #!/bin/bash
   cd backend && python bot.py
   ```
4. Click "Run" ✅

---

### **Option 4: AWS/Google Cloud** (Advanced)
- Heroku is being discontinued
- Use EC2 (AWS) or GCE (Google Cloud) for full control
- More expensive but most reliable ($5-20/month)

---

## 🔑 Environment Variables Setup

Add these to your deployment platform:

```
GOOGLE_API_KEY=your_primary_gemini_key
GOOGLE_API_KEY_FALLBACK=your_fallback_gemini_key
fmp=your_fmp_key
```

GitHub Actions also require repository secrets `VITE_ALPACA_API_KEY` and `VITE_ALPACA_SECRET_KEY`; these are workflow secrets, not frontend build variables.

### Paper-account reset

To start a clean paper-only validation:

1. Open GitHub Actions → **Reset Paper Account** → **Run workflow**.
2. Enter exactly `RESET PAPER`.
3. Confirm logs show `endpoint=https://paper-api.alpaca.markets/v2` and `verified zero positions`.

This manual workflow closes every position in Alpaca's paper account, resets dashboard trade history, and commits fresh paper metrics. It has no schedule and cannot call Alpaca's live endpoint.

### Vercel Frontend Functions

Set Vercel Root Directory to `frontend`. Keep `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` for the frontend client. Add these server-side variables in Project Settings → Environment Variables:

```
ALPACA_API_KEY=your_paper_trading_key
ALPACA_SECRET_KEY=your_paper_trading_secret
SUPABASE_URL=your_supabase_project_url
SUPABASE_ANON_KEY=your_supabase_anon_key
DASHBOARD_ALLOWED_EMAILS=your-login-email@example.com
```

Set frontend build variable `VITE_API_BASE_URL` to your Render service URL, for example:

```
VITE_API_BASE_URL=https://stock-trading-bot.onrender.com
```

Do not include a trailing slash. Vercel frontend then reads live research, positions, performance, long-term picks, and trade history from Render.

### Free overnight earnings analysis

Sidebar **Overnight Earnings** is read-only. It uses no paid provider and never submits broker orders:

- Finnhub free earnings calendar and headlines (`FINNHUB_KEY`)
- SEC EDGAR filing links (`SEC_USER_AGENT`, optional but recommended)
- Alpaca latest available quote (`VITE_ALPACA_API_KEY` and secret)
- Local deterministic scoring; no paid AI dependency
- Mid-cap (`$2B–$10B`) and large-cap (`$10B+`) earnings only

Set `SEC_USER_AGENT` in Render and GitHub Actions to a descriptive value containing a contact email:

```text
Stock-Trading-Bot contact: you@example.com
```

Endpoints:

- `GET /overnight_analysis`
- `GET /overnight_analysis/status`
- `POST /overnight_analysis/refresh`

SEC is free, but filing data can arrive after company release. Finnhub calendar remains event source; SEC provides official filing verification links. GitHub Actions syncs `data/overnight_analysis.json` as a static fallback. Render refreshes during `4:00–9:00 AM` and `4:00–8:00 PM` US/Eastern on weekdays. Upcoming calendar covers next seven days.

The browser does not call Finnhub directly. It reads one cached response from Render; if Render is unavailable, it reads the JSON snapshot generated by GitHub Actions. Finnhub is needed because earnings dates, estimates, company names, and market caps change; weekly calendar data cannot be hard-coded reliably. Page polling reads backend state only and does not create one Finnhub request per card.

Create your account in Supabase Authentication → Users. Disable public sign-ups and list your exact account email in `DASHBOARD_ALLOWED_EMAILS`. The anon key is public; never use Supabase service-role key in frontend or Vercel proxy.

Alpaca credentials stay server-side in Vercel. Remove `VITE_ALPACA_API_KEY` and `VITE_ALPACA_SECRET_KEY` from Vercel frontend variables. If previously deployed frontend included those keys, rotate them in Alpaca, then update GitHub Actions and Vercel values. Run locally with `npx vercel dev`; plain `npm run dev` does not serve `/api/*` functions.
Remove obsolete `DASHBOARD_PASSWORD` and `DASHBOARD_SESSION_SECRET` variables; Supabase Auth now handles sign-in.

---

## 📅 NEW FEATURE: Daily Research Scheduling

Your bot now:
1. **Only research once per day** (prevents API quota waste)
2. **Research window: 21:00-23:00 UTC** (9 PM - 11 PM)
3. **Auto-fallback:** If primary Gemini key hits quota, switches to `GOOGLE_API_KEY_FALLBACK`
4. **Trading continues:** Executes buy/sell signals all day with pre-researched data

### Adjust Research Window:
Edit `bot.py` line ~50-55:
```python
def is_research_window():
    now = datetime.now()
    
    # Change these hours to your preference (24-hour format, UTC)
    research_hour_start = 21  # 9 PM
    research_hour_end = 23    # 11 PM
    
    is_in_window = research_hour_start <= now.hour < research_hour_end
    return is_in_window
```

---

## 📊 FMP API Usage - Stock Fundamentals Research

**Where:** `fetch_fmp_data()` function in bot.py

**What it fetches:**
- Company sector & industry
- P/E Ratio (Price-to-Earnings)
- PEG Ratio (Growth-adjusted P/E)
- Debt-to-Equity ratio
- Business description

**Caching:** 48 hours (prevents wasting API credits)

**Perfect for:** Combining with Gemini AI for deeper analysis
- Gemini handles sentiment & catalyst analysis
- FMP handles valuation metrics
- Together = institutional-grade research ✅

---

## 🏠 Local Deployment

To run locally during market hours:

```bash
# Terminal 1: Start Backend
cd backend
python bot.py

# Terminal 2: Start Frontend
npm run dev
```

Visit: http://localhost:5174

---

## 🔄 Monitoring Your Bot

Once deployed:

1. **Check Research Status:**
   ```bash
   curl https://your-deployment-url/research
   ```

2. **Check Trading Performance:**
   ```bash
   curl https://your-deployment-url/performance
   ```

3. **Check Current Positions:**
   ```bash
   curl https://your-deployment-url/positions
   ```

---

## ⚠️ Important Considerations

1. **Time Zone:** Research window is UTC. Adjust for your timezone!
2. **Market Hours:** Bot trades during market hours (9:30 AM - 4:00 PM ET)
3. **Paper Trading:** Currently uses Alpaca PAPER mode (simulated, no real money)
4. **Logs:** Check deployment logs for research/trading activity
5. **API Costs:**
   - Gemini: Free tier ~10k requests/day ✅
   - FMP: Free tier 250 requests/day ✅
   - Alpaca: Free (paper trading) ✅

### How Long-Term Picks Become Trades

The trading strategy reads `data/longterm_picks.json` and adds fresh picks to its candidate list. Picks older than 14 days are ignored. Each eligible pick still must pass market-open, available-buying-power, existing-position, duplicate-order, and position-size checks.

Research workflow now refreshes long-term picks before committing JSON files. If no orders appear, inspect logs for:

- `Picks stale` — run the research workflow or refresh long-term picks.
- `QUANTITY_ZERO` / `CASH_INSUFFICIENT` — buying power cannot support one share.
- `EXISTING_POS` / `PENDING_ORDER` — safety guard blocked duplicate exposure.
- `PUMP_GUARD` — price moved too far above research price for lower-grade research signals.
- `REGIME_BRAKE` — SPY is in a bear trend; new buys are paused. Exits and stops still run.
- `BUY_QUOTA` / `POSITION_CAP` — the `[REGIME]` log line shows the active limits (bull, caution or bear).

Keep Alpaca in paper mode while validating fills. Confirm order IDs and filled quantities in `/trade_history`; an order submission alone does not guarantee a fill.

---

## 🆘 Troubleshooting

### Bot not researching?
- Check time is within research window (21:00-23:00 UTC)
- Check `LAST_GEMINI_RESEARCH` hasn't been researched today
- Verify Gemini API keys are valid

### Quota errors?
- Bot auto-switches to `GOOGLE_API_KEY_FALLBACK`
- Check logs for "Switching to fallback key"
- Add more keys if needed (separate by commas in env)

### Portfolio not updating?
- Ensure `/positions` endpoint is responding
- Check trading execution logs
- Verify Alpaca connection

---

## 🎯 Next Steps

1. Choose deployment platform (Railway recommended ⭐)
2. Push code to GitHub
3. Set up environment variables
4. Monitor initial research cycle
5. Adjust research window if needed
6. Let bot run during market hours!

Happy trading! 🚀📈
