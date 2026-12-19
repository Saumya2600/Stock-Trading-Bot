from datetime import datetime
import time
import re
from lumibot.strategies.strategy import Strategy
from utils import safe_print, is_market_open, seconds_until_market_open
import state
import market_regime
from market_regime import MAX_OPEN_POSITIONS

MAX_LONGTERM_PICK_AGE_DAYS = 14
# Matches the research liquidity gate: a name under five dollars is a shell, and
# a report written before the gate existed can still be sitting on disk.
MIN_TRADE_PRICE = 5.0

class DeepResearchBot(Strategy):
    def initialize(self, one_shot=False):
        # For one-shot execution, use 1 second sleeptime; otherwise 3 minutes
        self.sleeptime = "1S" if one_shot else "3M"
        self.fast_period = 9
        self.slow_period = 21
        self.symbols = []
        self.benchmark_initialized = False
        self.one_shot = one_shot
        self.iterations = 0

    def on_filled_order(self, position, order, price, quantity, multiplier):
        symbol = order.asset.symbol
        side = "BUY" if order.side == "buy" else "SELL"
        report = state.research_reports.get(symbol, {})
        signal_data = state.latest_signals.get(symbol, {})
        stop_loss = float(report.get("stop_loss", 0.0))
        self.log_message(f"[TRADE] {side} {symbol} x{quantity} @ ${price} filled")
        state.trade_history.append({
            "timestamp": datetime.now().isoformat(),
            "symbol": symbol,
            "side": side,
            "quantity": float(quantity),
            "price": float(round(price, 2)),
            "ai_grade": int(report.get("ai_grade", 50)),
            "signal": str(signal_data.get("signal", "Hold")),
            "stop_loss": stop_loss
        })
        state.portfolio_performance["trades_count"] += 1
        state.save_app_state()
        self.log_message(f"[TRADE] Recorded. Total trades: {len(state.trade_history)}")

    def _benchmark_price(self, symbol):
        """SPY mark straight from Alpaca's data API.

        Lumibot can hand back 0 for a symbol it never subscribed to, and a zero
        SPY seed turns every alpha number on the dashboard into a fake 0.00%.
        """
        try:
            import requests as _req
            from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
            res = _req.get(
                f"https://data.alpaca.markets/v2/stocks/{symbol}/snapshot",
                headers={
                    "Apca-Api-Key-Id": ALPACA_API_KEY,
                    "Apca-Api-Secret-Key": ALPACA_SECRET_KEY,
                },
                timeout=5,
            )
            payload = res.json() if res.ok else {}
            price = (payload.get("latestTrade") or {}).get("p") or (payload.get("dailyBar") or {}).get("c") or 0
            return float(price or 0)
        except Exception as e:
            self.log_message(f"[BENCHMARK] {symbol} price lookup failed: {e}")
            return 0.0

    def _trading_candidates(self):
        """Return research reports plus eligible long-term picks not in reports."""
        candidates = dict(state.research_reports)
        picks_data = state.longterm_data or {}
        picks = picks_data.get("picks", [])
        updated_at = picks_data.get("last_updated")

        if not isinstance(picks, list) or not updated_at:
            return candidates

        try:
            age_days = (datetime.now() - datetime.strptime(updated_at, "%Y-%m-%d %H:%M")).total_seconds() / 86400
        except (TypeError, ValueError):
            self.log_message("[LONGTERM] Invalid last_updated; ignoring long-term picks")
            return candidates

        if age_days > MAX_LONGTERM_PICK_AGE_DAYS:
            self.log_message(
                f"[LONGTERM] Picks stale ({age_days:.1f}d old, max {MAX_LONGTERM_PICK_AGE_DAYS}d); "
                "refresh research before buying"
            )
            return candidates

        for pick in picks:
            if not isinstance(pick, dict):
                continue
            symbol = str(pick.get("symbol", "")).upper().strip()
            try:
                price = float(pick.get("price", 0) or 0)
            except (TypeError, ValueError):
                self.log_message(f"[LONGTERM] Invalid price for {symbol or 'unknown'}; skipping")
                continue
            if not symbol or price <= 0 or symbol in candidates:
                continue

            sentiment = str(pick.get("market_sentiment", ""))
            sentiment_match = re.search(r"(\d{1,3})\s*/\s*100", sentiment)
            grade = int(sentiment_match.group(1)) if sentiment_match else 70
            candidates[symbol] = {
                **pick,
                "price": price,
                "ai_grade": grade,
                "stop_loss": round(price * 0.90, 2),
                "_source": "longterm_pick",
            }
            self.log_message(f"[LONGTERM] Added {symbol} candidate (grade={grade})")

        return candidates

    def on_trading_iteration(self):
        if not is_market_open():
            safe_print("[BOT] Market closed.")
            if self.one_shot:
                safe_print("[BOT] One-shot mode active during closed market. Exiting.")
                import os
                os._exit(0)
            else:
                safe_print("[BOT] Sleeping until open.")
                sleep_sec = max(60, seconds_until_market_open())
                time.sleep(sleep_sec)
                return

        if not self.benchmark_initialized:
            stored_value = float(state.portfolio_performance.get("bot_start_value") or 0)
            stored_spy = float(state.portfolio_performance.get("spy_start_price") or 0)
            try:
                portfolio_value = float(self.get_portfolio_value() or 0)
            except Exception as e:
                self.log_message(f"[BENCHMARK ERROR] portfolio value unavailable: {e}")
                portfolio_value = 0.0
            spy_price = self._benchmark_price("SPY") if stored_spy <= 0 else 0.0
            if stored_value <= 0 and portfolio_value > 0:
                state.portfolio_performance["bot_start_value"] = portfolio_value
            if stored_spy <= 0 and spy_price > 0:
                state.portfolio_performance["spy_start_price"] = spy_price
            seeded = stored_value <= 0 or stored_spy <= 0
            if seeded:
                # Persist immediately, otherwise every restart re-seeds and
                # "since inception" silently becomes "since last boot".
                state.save_app_state()
            self.log_message(
                f"[BENCHMARK] Value: ${state.portfolio_performance['bot_start_value']:.2f} | "
                f"SPY: ${state.portfolio_performance['spy_start_price']:.2f} "
                f"({'seeded' if seeded else 'restored'})"
            )
            # Half a benchmark is worse than none: every alpha number would be
            # fiction. Leave it unseeded and try again next cycle.
            if (
                float(state.portfolio_performance.get("bot_start_value") or 0) <= 0
                or float(state.portfolio_performance.get("spy_start_price") or 0) <= 0
            ):
                self.log_message("[BENCHMARK] Benchmark incomplete; skipping trade evaluation this cycle")
                return
            self.benchmark_initialized = True

        candidates = self._trading_candidates()
        if not candidates:
            self.log_message("[WAITING] Research engine still scanning... will trade once reports arrive.")
            return

        current_value = self.get_portfolio_value()
        # IMPORTANT: Alpaca paper cash can be deeply negative due to order-history replay.
        # Use BUYING_POWER instead of CASH for sizing — buying_power reflects actual available margin.
        try:
            import requests as _req
            from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
            _headers = {"Apca-Api-Key-Id": ALPACA_API_KEY, "Apca-Api-Secret-Key": ALPACA_SECRET_KEY}
            _acct = _req.get("https://paper-api.alpaca.markets/v2/account", headers=_headers, timeout=5).json()
            raw_cash = float(_acct.get("cash", 0))
            buying_power = float(_acct.get("buying_power", 0))
            # Use buying_power for paper account (cash is often negative due to history replay)
            # Cap at 50% of buying_power to be conservative
            available_cash = min(buying_power * 0.5, max(buying_power, 0))
            self.log_message(f"[CASH] Alpaca cash=${raw_cash:.2f}, buying_power=${buying_power:.2f} → using=${available_cash:.2f} for sizing")
        except Exception as _e:
            available_cash = max(0.0, self.get_cash())
            self.log_message(f"[CASH FALLBACK] get_cash()=${available_cash:.2f} (direct query failed: {_e})")
        traded_this_cycle = 0

        # --- Deduplicate ticker aliases (GOOG vs GOOGL = same underlying, keep only GOOGL)
        TICKER_ALIASES = {"GOOG": "GOOGL"}  # prefer GOOGL over GOOG
        seen_underlying = set()  # track canonical tickers already processed
        all_positions = self.get_positions()
        open_positions = [p for p in all_positions if float(getattr(p, "quantity", 0) or 0) > 0]
        self.log_message(f"[PORTFOLIO] value=${current_value:.2f} | cash=${available_cash:.2f} | positions={len(open_positions)}")

        # --- Market regime brake -----------------------------------------
        # SPY trend decides how many new positions the bot may open and how
        # much risk it may take per trade. Bear market = no new buys. If the
        # SPY lookup fails, cautious limits apply instead of none.
        regime_info = market_regime.fetch_market_regime()
        regime = regime_info.get("regime", "unknown")
        limits = market_regime.limits_for(regime)
        position_cap = limits["max_positions"]
        risk_per_trade = limits["risk_per_trade"]
        max_new_buys = limits["max_new_buys"]
        new_buys = 0
        self.log_message(
            f"[REGIME] {regime.upper()} | SPY={regime_info.get('price')} "
            f"sma50={regime_info.get('sma_fast')} sma200={regime_info.get('sma_slow')} "
            f"drawdown={regime_info.get('drawdown_pct')}% | cap={position_cap} "
            f"risk={risk_per_trade:.3f} new_buys/cycle={max_new_buys} | {regime_info.get('reason')}"
        )

        for symbol, report in list(candidates.items()):
            if symbol.startswith("_"):
                continue
            # Skip duplicate alias (e.g. GOOG when GOOGL already present or processed)
            canonical = TICKER_ALIASES.get(symbol, symbol)
            if canonical in seen_underlying:
                self.log_message(f"[SKIP] {symbol}: DUPLICATE_ALIAS of {canonical}, already handled")
                continue
            seen_underlying.add(canonical)
            try:
                ai_grade = report.get("ai_grade", report.get("grade", 50))
                try:
                    ai_grade = int(ai_grade)
                except Exception:
                    ai_grade = 50
                last_price = report.get("price", 0)
                stop_loss = report.get("stop_loss", last_price * 0.93)
                source = report.get("_source", "research")
                self.log_message(
                    f"[EVAL] {symbol}: source={source}, grade={ai_grade}, "
                    f"price={last_price}, stop={stop_loss:.2f}"
                )
                if last_price <= 0:
                    self.log_message(f"[SKIP] {symbol}: price=0")
                    continue
                if float(last_price) < MIN_TRADE_PRICE:
                    self.log_message(
                        f"[SKIP] {symbol}: PENNY price=${float(last_price):.2f} < ${MIN_TRADE_PRICE:.2f} floor"
                    )
                    continue

                signal_data = state.latest_signals.get(symbol, {})
                fast_sma = signal_data.get("fast_sma", 0)
                slow_sma = signal_data.get("slow_sma", 0)
                golden_cross = fast_sma > slow_sma > 0

                max_risk = current_value * risk_per_trade
                risk_per_share = max(last_price - stop_loss, 0.01)
                quantity = int(max_risk / risk_per_share)

                # Cap position size using AVAILABLE CASH (not portfolio %) to avoid quantity=0 on high-price stocks
                cash = available_cash  # use pre-fetched cash (avoids repeated broker calls)
                max_spend = cash * 0.95  # never spend more than 95% of cash in one order
                current_px = self.get_last_price(symbol) or last_price
                if current_px > 0 and quantity * current_px > max_spend:
                    quantity = int(max_spend / current_px)
                # Ensure at least 1 share if we can afford it (fixes quantity=0 for expensive stocks)
                if quantity == 0 and current_px > 0 and cash >= current_px:
                    quantity = 1

                existing_pos = self.get_position(symbol)
                # Sanitize ghost positions: Lumibot may track positions with 0 quantity (state desync)
                if existing_pos is not None:
                    pos_qty = float(getattr(existing_pos, 'quantity', 0) or 0)
                    if pos_qty <= 0:
                        self.log_message(f"[GHOST POS] {symbol}: Lumibot thinks pos exists but qty={pos_qty} — treating as empty")
                        existing_pos = None

                self.log_message(f"[DEBUG] {symbol}: cash=${cash:.2f}, qty_calc={quantity}, existing_pos={existing_pos is not None}, current_px={current_px:.2f}")
                # Existing holdings are always checked for exits first, so the
                # regime brake can never trap a position past its stop.
                if existing_pos:
                    current_price = self.get_last_price(symbol)
                    if ai_grade <= 40 or (fast_sma > 0 and slow_sma > 0 and fast_sma < slow_sma) or (current_price <= stop_loss):
                        pending_match = False
                        for o in self.get_orders():
                            if o.asset.symbol == symbol and o.side == "sell":
                                pending_match = True
                                break

                        if not pending_match:
                            self.log_message(f"🔴 SELL ORDER: {symbol} — Exit (Grade {ai_grade})")
                            self.sell_all(symbol)
                            traded_this_cycle += 1
                    continue

                # New buys: regime brake -> per-cycle quota -> position cap -> grade.
                if max_new_buys <= 0:
                    self.log_message(f"[SKIP] {symbol}: REGIME_BRAKE {regime.upper()} — new buys paused")
                    continue
                if new_buys >= max_new_buys:
                    self.log_message(f"[SKIP] {symbol}: BUY_QUOTA {new_buys}/{max_new_buys} new buys this cycle (regime={regime})")
                    continue
                if len(open_positions) >= position_cap:
                    self.log_message(f"[SKIP] {symbol}: POSITION_CAP {len(open_positions)}/{position_cap} open (regime={regime})")
                    continue
                if ai_grade >= 55:  # Aggressive: Buy anything with positive AI conviction
                    if quantity <= 0:
                        self.log_message(f"[SKIP] {symbol}: QUANTITY_ZERO qty={quantity} (risk=${max_risk:.2f})")
                        continue
                    
                    current_price = self.get_last_price(symbol)
                    pump_pct = (current_price - last_price) / last_price * 100 if last_price > 0 else 0
                    
                    # For grade >= 70: ignore pump, buy anyway. For 55-69: enforce 5% pump guard
                    if ai_grade < 70 and current_price > last_price * 1.05:
                        self.log_message(f"[SKIP] {symbol}: PUMP_GUARD pumped {pump_pct:.1f}% (grade={ai_grade}<70) — current=${current_price:.2f} vs research=${last_price:.2f}")
                        for o in self.get_orders():
                            if o.asset.symbol == symbol and o.side == "buy":
                                self.cancel_order(o)
                        continue
                    elif pump_pct > 5:
                        self.log_message(f"[WARN] {symbol}: Pumped {pump_pct:.1f}% but grade={ai_grade}>=70, BUYING ANYWAY")

                    # Re-check quantity against live price using buying_power-based cash
                    cost = quantity * current_price
                    if cost > available_cash:
                        quantity = int(available_cash / current_price)
                    if quantity == 0 and available_cash >= current_price:
                        quantity = 1
                    
                    if quantity <= 0:
                        self.log_message(f"[SKIP] {symbol}: CASH_INSUFFICIENT live_price=${current_price:.2f}, avail=${available_cash:.2f}")
                        continue
                    
                    pending_match = False
                    for o in self.get_orders():
                        if o.asset.symbol == symbol and o.side == "buy":
                            pending_match = True
                            break
                    
                    if pending_match:
                        self.log_message(f"[SKIP] {symbol}: PENDING_ORDER already submitted")
                        continue
                    
                    self.log_message(f"🟢 BUY ORDER: {symbol} x{quantity} @ ~${current_price:.2f} (Grade {ai_grade}, regime {regime})")
                    order = self.create_order(symbol, quantity, "buy")
                    self.submit_order(order)
                    traded_this_cycle += 1
                    new_buys += 1
                    open_positions.append(order)
                else:
                    self.log_message(f"[HOLD] {symbol}: grade={ai_grade} below 55 and no position")

            except Exception as e:
                self.log_message(f"[TRADE ERROR] {symbol}: {e}")

        # --- Exit coverage -------------------------------------------------
        # Research rewrites the report set every cycle. A holding that falls out
        # of it is no longer in `candidates`, so without this pass it would never
        # be evaluated again and its stop would never fire.
        known = {str(s).upper() for s in candidates}
        for pos in all_positions:
            symbol = getattr(getattr(pos, "asset", None), "symbol", None)
            if not symbol or symbol.upper() in known:
                continue
            quantity = float(getattr(pos, "quantity", 0) or 0)
            if quantity <= 0:
                continue
            report = state.research_reports.get(symbol, {}) or {}
            stop_loss = float(report.get("stop_loss", 0) or 0)
            if stop_loss <= 0:
                basis = float(getattr(pos, "avg_fill_price", 0) or 0)
                stop_loss = round(basis * 0.93, 2) if basis > 0 else 0
            if stop_loss <= 0:
                self.log_message(f"[ORPHAN] {symbol}: held but no report, stop or cost basis — leaving it")
                continue
            price = self.get_last_price(symbol) or 0
            if price <= 0:
                continue
            if price <= stop_loss:
                if any(o.asset.symbol == symbol and o.side == "sell" for o in self.get_orders()):
                    continue
                self.log_message(
                    f"🔴 SELL ORDER: {symbol} — untracked holding hit stop ${price:.2f} <= ${stop_loss:.2f}"
                )
                self.sell_all(symbol)
                traded_this_cycle += 1

        try:
            current_bot_val = self.get_portfolio_value()
            current_spy = self.get_last_price("SPY")
            bot_roi = ((current_bot_val - state.portfolio_performance["bot_start_value"]) / state.portfolio_performance["bot_start_value"]) * 100 if state.portfolio_performance["bot_start_value"] else 0.0
            spy_roi = ((current_spy - state.portfolio_performance["spy_start_price"]) / state.portfolio_performance["spy_start_price"]) * 100 if state.portfolio_performance["spy_start_price"] else 0.0
            state.portfolio_performance["bot_roi"] = float(bot_roi)
            state.portfolio_performance["spy_roi"] = float(spy_roi)
            self.log_message(f"[STATS] ALPHA PULSE | Bot: {bot_roi:+.2f}% | SPY: {spy_roi:+.2f}% | Alpha: {bot_roi - spy_roi:+.2f}% | Trades: {state.portfolio_performance['trades_count']}")
        except Exception as e:
            self.log_message(f"[ROI ERROR] {e}")

        self.iterations += 1
        if self.one_shot and self.iterations >= 1:
            self.log_message("[ONE-SHOT] Trading cycle complete. Waiting for fills...")
            initial_trades = len(state.trade_history)
            # Give pending orders time to fill before exiting (up to 60 seconds)
            for i in range(60):
                pending = [o for o in self.get_orders() if o.status not in ["filled", "canceled"]]
                trades_recorded = len(state.trade_history) - initial_trades
                self.log_message(f"[ONE-SHOT] Wait {i+1}/60: {len(pending)} pending, {trades_recorded} trades recorded")
                if not pending and trades_recorded > 0:
                    self.log_message(f"[ONE-SHOT] All orders complete. {trades_recorded} trades saved. Exiting.")
                    break
                time.sleep(1)
            import os as _os
            _os._exit(0)
