# Loss review

A weekly, read-only review of the bot's losing and break-even BloFin demo trades. It
explains, in code and fixed wording (no model), whether a loss was "close to paying".

**What counts.** Closed bot demo trades (source `paper_execution`) whose R after the
estimated 0.06% taker fee is zero or negative. Net R under -0.1 is a loss, otherwise
break-even. Winners, hand trades, unfilled orders and guest sandboxes are skipped.

**Per trade** (stored once per trade per week in `loss_reviews`):
- best price reached before the stop, in R (the Journal's `mfe_price`, else candles fully inside the trade);
- the nearest swing high (short: swing low) against the trade at entry on the trade's own
  timeframe, 1h and 4h, its distance in R and whether price reached it before the stop;
- what-ifs, each "would it have ended positive after fees?": take-profit 1 at the nearest
  swing; take-profit 1 at 0.5R; the original stop instead of break-even (only when the
  stop had been moved; it follows the candles after the exit to the plan's TP1 or the stop,
  stop first when one candle holds both);
- the 4h trend at entry (close against its EMA-50, as the Nested filter) with or against the trade;
- the ATR(14) percentile at entry over the last 200 candles of the trade's timeframe;
- one templated sentence.

**No look-ahead.** Swings, trend and volatility use only candles closed by the entry time;
a swing needs two closed candles on each side. Best price and what-ifs are hindsight on purpose.

**Limits.** A candle does not say which extreme came first, so the best price can be
understated and a one-candle tie counts against the what-if. A take-profit is modelled as a
full exit. A trade that hit TP1 and then break-even is judged on its recorded exit.

**Totals.** "6 of 9 losers reached 0.5R first", and the other counts, split by strategy,
timeframe (chart) and coin.

**Where it shows.**
- Telegram: Sunday evening (from 18:00 UTC) weekly message, switch "Weekly loss review" on
  Settings -> Alerts (default on); optional daily message, switch "Daily loss review" (default off).
  Messages carry coin, direction, strategy family and chart only: no ids. Both codes
  (`loss_review_weekly`, `loss_review_daily`) must also be in `TELEGRAM_SAFETY_ALERT_ALLOWLIST`.
- App: Trades -> Stats -> Loss review (bot tab), with week navigation. API: `GET /journal/loss-review`.
- Agent: the newest stored weekly summary (`loss_review_summaries.agent_text`, at most 700 characters),
  read when the question is about losing trades.

**Safety.** Read-only. It reads the Journal and the public candle endpoint the trade review
already uses; it places no order and changes no trade, plan or setting.

Code: `services/loss_review_math.py`, `loss_review_report.py`, `loss_review.py`.
