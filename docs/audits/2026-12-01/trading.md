# Trading logic, risk and money figures: audit, 1 December 2026

Audited commit: `62a82fe7` (main, 30 Nov 2026). Area: trading.

This was a read-and-report audit. No production code was changed, nothing was deployed,
no service (Render, BloFin, Telegram) was called, no order was placed, no secret was read,
and no test was run. Every finding was read in the code. Two parts of the work (stop
protection, and money figures with skip reasons) were first read by helper reviewers. I
re-read the code for the findings marked **re-read**. The others are marked
**reviewer-read**: I did not open those lines again myself.
Anything not confirmed in code is marked **UNVERIFIED**.

## One-page summary

**Real money is not at risk from anything I found.** All findings concern the BloFin demo
account, the quality of the test, and the figures shown.

**1. The live bot does not trade exactly what was backtested.** The 3-year report picked
these settings: D-line on 1h, entry on the retest of the line, stop at least 1.5% away;
Nested on 1h only. Three differences matter:

- D-line enters at market, because retest entry is not supported on demo. The report's
  own table shows market entry at the breakout lost in the blind year (−6.8R on 141
  trades), while the retest entry made +3.7R.
- Nested also runs on 15m (three coins) with a 4h-trend filter. The report says to drop
  15m (−39.7R in the blind year). The 4h-trend result it relies on was found after the
  fact, on 1h trades only, and the coin choice follows a blind-year look.
- The bot checks targets once per cycle against the last price. The backtest fills a target
  the moment price touches it. Stops are covered by the BloFin backup stop, but targets
  are not. Live results will lean below the backtest.

**2. One gap can leave a position with no stop.** If a stepped-exit entry fills in a size
that cannot be split into the exit legs (for example a partly filled, then cancelled
entry), the bot raises the kill switch and does nothing else. No bot stop and no backup
stop is placed. Several smaller gaps (late backup stop, silent first-read failures,
D-line ladders outside the startup check) widen the same risk.

**3. The previous fix for stuck trade records is incomplete.** Some commands can still
never resolve, keep a slot among the 20 the bot looks after, and after 20 of them newer
trades are not managed. Also the scan-cap fix rotates scopes in only one of three code
paths, and a scope that is not scanned leaves no record.

**4. Money figures.** The dashboard card, journal stats and win-rate definition agree.
But the Autonomous per-strategy cards still file bot trades as "Unassigned" and use a
different win rate. Telegram daily, weekly and monthly figures are estimates, not BloFin's
numbers. The SFP self-stop can silently un-stop.

**5. Skip reasons** are mostly recorded. The UI shows wrong labels for several important
ones (including the SFP self-stop), and a repeated reason can show the wrong one.

Counts: critical 0, high 5, medium 14, low 6.

Suggested order, one change each: stop on unsplittable entries; D-line entry (decide:
build retest or stop calling it the backtested setup); target fill rule; stuck-record
cleanup; Autonomous stats; Nested 15m decision; then the medium items.

---

## Critical

None found.

## High

### H-1. Live D-line is the market-entry variant, which the backtest found negative in the blind year  (re-read)

- **Where:** `backend/src/app/services/governed_blofin_demo.py:1119-1121` (retest entry refused:
  `dline_retest_entry_unsupported_on_demo`); `docs/strategies/backtest_report_2026-11-26.md`
  scenario table "Entry: market at the breakout" vs "retest of the line";
  `docs/current_status.md` and `docs/architecture.md` describe live D-line as "1h, minimum stop 1.5%".
- **What can go wrong:** the chosen D-line setting was 1h, stop ≥1.5%, **retest** entry. Live
  has the same chart, stop floor and exits, but a market entry. For that variant the report
  shows +38.5R (190 trades) in the first two years and −6.8R (141 trades, −0.048R each) in the
  blind year. The retest version had +3.7R on 90 trades, itself within noise.
- **Scenario:** the demo D-line result is read as a test of the backtested design. It is a
  different design with a negative blind-year result. A weak demo outcome, or a good one,
  proves nothing about the retest setting.
- **Likelihood:** certain (it is the code path). Impact: misleading test, not money.
- **Fix:** either build the resting retest entry on demo, or label live D-line as "market-entry
  variant" in the status docs and the strategy card, and expect about zero per trade.

### H-2. Targets fill on the last price at each cycle; the backtest fills on any touch  (re-read)

- **Where:** `services/partial_exits/demo.py:1-50` (docstring: each step "reads the mark" and closes
  at market); reviewer-read: the venue `mark_price` takes the ticker `last`, with no timestamp check
  (`providers/exchange/governed_blofin_partial_exits.py:196-204`).
  Backtest: `research/backtests/bt3y_common.py` `simulate()` (target fills when the 1-minute high or low touches it).
- **What can go wrong:** a wick that touches TP1 or TP2 between two bot cycles, then falls
  back, fills in the backtest but not live. Stops do not have this gap because the BloFin backup
  stop reacts at once. The bias is one-sided (targets missed, stops hit).
- **Scenario:** a Nested long reaches 0.75R for 20 seconds between polls and reverses to the
  stop. Backtest: +0.11R from TP1 first, then a smaller loss. Live: full loss.
- **Likelihood:** common on 15m, less on 1h. Cost grows with a slow cycle (the single worker thread
  can wait on Binance budget, see the earlier audit's M-5).
- **Fix:** decide each cycle with the 1-minute candle highs and lows since the last step, not only
  the last price. Or rest reduce-only limit orders for the targets.

### H-3. A stepped-exit entry that cannot be split gets no stop at all  (re-read)

- **Where:** `services/governed_blofin_demo.py:2615-2623`; `services/partial_exits/ladder.py:107-180`.
- **What can go wrong:** the ladder is rebuilt from the filled size. If that returns a refusal
  (`position_not_lot_multiple`, `leg_below_minimum`), the code arms the kill switch and returns
  `demo_ladder_unmanageable_operator_hold`. Neither the bot stop nor the backup stop is placed.
  The entry went out with no attached stop. The page tells the owner but protects nothing.
- **Scenario:** a market entry fills partly and the rest is cancelled. The filled size is not a
  lot multiple. The position stays open on BloFin with no stop until a person acts.
- **Likelihood:** low to medium (partial fills on thin demo books).
- **Fix:** on a refusal, still place the whole-position backup stop (size −1) and run a single
  whole-position bot stop, or close the position reduce-only. Check the worst-case partial size
  at plan time.

### H-4. The fix for stuck trade records is incomplete  (reviewer-read)

- **Where:** `services/governed_blofin_demo.py:2812-2839` (exclusions), `:2293`
  (`demo_ambiguous_operator_hold`), `:2843-2845` (log only); `services/venue_submit_dispatcher.py:333-345, ~870-882`.
- **What can go wrong:** the list excludes only commands proven unsent, rejected, or cancelled. A
  command marked "send ambiguous" with no order ever posted (kill switch active, epoch changed, or
  plan expired at send) never becomes terminal. Commands left as created or leased also stay. The
  query is oldest first with a limit of 20.
- **Scenario:** 20 such commands pile up, for example while the kill switch is on and the ladder
  code arms it itself. Newer open positions then get no reconciliation, stop management or alert.
  The only signal is a log warning.
- **Likelihood:** low today, grows with each blocked entry.
- **Fix:** order commands with fills or an open position first; move "ambiguous, no order on the
  venue, older than valid-until plus a margin" to a terminal state; page when the window is full.

### H-5. Autonomous per-strategy stats still file bot trades under "Unassigned"  (re-read)

- **Where:** `services/autonomous_strategy_stats.py:109-125` (group by `user_strategy_id`),
  `:205-211` (win rate = wins ÷ all closed; missing P&L shown as 0).
  The journal rows written for bot trades carry the strategy version, not the strategy
  (`services/canonical_paper_execution.py:1055-1075`). The earlier stats fix
  only patched `journal_statistics_service._strategy_from_version`.
- **What can go wrong:** every bot trade lands in "unassigned", so each strategy card shows no
  trades. Win rate here counts breakeven and not-yet-filled results as non-wins, so it differs
  from the dashboard card and journal stats (wins ÷ wins+losses). Missing P&L shows as $0.00.
- **Likelihood:** certain. I did not check which endpoint the frontend uses for each screen.
- **Fix:** group by `coalesce(user_strategy_id, version's strategy)`, use the decided-trade
  denominator, and return null P&L when no closed row has one.

## Medium

### M-1. Nested runs on 15m, and the 4h filter is supported only by a post-hoc, 1h-only result  (re-read)

- **Where:** staging settings in `docs/current_status.md` (Nested 15m on ETH, ZEC, TAO;
  `GOVERNED_DEMO_NESTED_HTF_TREND_TIMEFRAMES=15m`); code `core/config.py:352-365`,
  `services/governed_blofin_demo.py:1071-1105`.
- **Issue:** the report's "Drop" column lists 15m. "Chart 15m only" with the chosen exits:
  +1.0R then −39.7R in the blind year. The report states the 4h-trend split "was noticed after
  the fact … an idea to check on demo, not a result" and measured it on 1h. The status note says
  the 15m coin set (without BTC and HYPE, 4h trend only) was found after seeing the blind year,
  which makes the +11.9R figure a selected subset. The per-coin 15m choice is not in code; it comes
  from which strategies are enabled (**UNVERIFIED** on staging).
- **Scenario:** 15m trades dominate the Nested count and the demo result, and are read as evidence
  for the 1h setting.
- **Fix:** tag 15m Nested trades as an experiment in stats, report 1h Nested separately, and write
  the expected result before judging it.
- **Filter code itself is correct** (see "Checked and found sound").

### M-2. The exit proof fails for a partly filled, then cancelled entry  (re-read)

- **Where:** `providers/exchange/governed_blofin_exit.py:274` compares the raw history state to
  `entry.status`; `providers/exchange/demo_reconciliation.py:235` turns `partially_canceled` into
  `canceled`.
- **Issue:** `"partially_canceled" != "canceled"` raises "Demo entry history identity mismatch".
  The exit proof can then never succeed for that trade: the position is closed on BloFin, never
  resolved, and the coin stays blocked. The earlier fix covered closing orders only.
- **Fix:** normalise both sides with the same cancelled set.

### M-3. An unreadable hold gate blocks the stop close  (re-read)

- **Where:** `services/partial_exits/demo.py:189-191`; `services/governed_blofin_demo.py:2627-2629`.
- **Issue:** if reading kill-switch, pause or daily-lock state fails, the result
  `hold_state_unavailable` is not in `STOP_ONLY_HOLD_REASONS`, so a crossed stop is not closed and
  the backup stop is not placed or moved. Exits should never wait on that read.
- **Likelihood:** low (needs a database read error). **Fix:** treat it as stop-only.

### M-4. D-line ladders skip the startup check that requires the backup stop  (reviewer-read)

- **Where:** `core/config.py:1278-1291` checks only `governed_demo_ladder_families`;
  D-line ladders run with `governed_demo_partial_exits_enabled` plus demo data mode.
- **Issue:** a lost `GOVERNED_DEMO_LADDER_BACKUP_STOP` leaves D-line ladders with no BloFin stop.
- **Fix:** require the backup stop (or the explicit override) whenever partial exits are enabled.

### M-5. The backup stop is placed late in the first cycle  (reviewer-read)

- **Where:** `services/governed_blofin_demo.py:2088, 2386-2474`; `partial_exits/demo.py:302-308`.
- **Issue:** after the entry fills, the bot reads reconciliation, fills, liquidation and the exit
  proof (several signed calls) before it places the backup stop. A kill or crash in that stretch
  leaves a ladder entry with no stop until restart. The shutdown change says "never between an
  entry and its protection", but the protection is a later step.
- **Fix:** place the backup stop right after the entry fills are recorded.

### M-6. A failing first entry read leaves a position unprotected and silent  (reviewer-read)

- **Where:** `services/governed_blofin_demo.py:2529-2563`, called from `:2291`.
- **Issue:** if `reconcile` raises before any fill is recorded (for example `fill_totals_incomplete`),
  only a warning is logged. No step, no backup stop, no page. The earlier page fires only when fills
  were recorded.
- **Fix:** page after N consecutive failures, or when reconcile fails and the venue position is not zero.

### M-7. The scan-cap rotation covers one of three paths; dropped scopes leave no record  (re-read, partly)

- **Where:** rotation only in `workers/watcher_paper_targets.py:305-318` (`_fair_share`). The explicit
  assignment path (`services/watcher_assignment_service.py:404-440`, symbol order, then
  `cycle_capacity_reached`) and `list_paper_scan_targets` (`watcher_paper_targets.py:245`) take the
  first N. Default cap is 20 (`core/config.py:539`; `.env.example:266`); the status note counts 46
  strategies. Dropped scopes log one warning per process and write no record
  (`watcher_paper_targets.py:307-318`, reviewer-read).
- **Issue:** if staging uses assignments, the same late symbols are never scanned. A setup is only
  actionable on its confirming candle, so a missed scan is a lost trade with no trace. The status note
  says every strategy is scanned about every 60-70 s, which does not fit a cap of 20 with 46
  strategies unless staging overrides the cap (**UNVERIFIED**).
- **Fix:** rotate in every path; record a "not scanned: cap" marker per dropped scope each cycle.

### M-8. The SFP forward test can un-stop, and its R mixes two bases  (re-read, partly)

- **Where:** `services/sfp_forward_test.py:98-110` (`_trade_r`), `:79-100` (replay), `:260-294`.
- **Issue:** each trade's R is BloFin net ÷ planned risk when filled, otherwise a flat-fee price
  estimate. The rules are replayed on every call. When the mirror later replaces an estimate with
  BloFin's figure, the running total can move back above −8R and entries resume after the one-time
  page said the test stopped. Only closed trades count, so open ones can overshoot the 100-trade or
  −8R line (small: 0.25% risk). `planned_risk_amount` is the plan's own risk (`governed_blofin_demo.py:1623`),
  so no 0.25% / 1% mix-up exists. It is measured at the 10 bps adverse zone edge, so R is a few percent low.
- **Fix:** persist the stop (the audit row already exists) and refuse entries while it exists.

### M-9. SFP runs on 1h with a single target; no backtest covers that  (re-read)

- **Where:** `docs/current_status.md` (SFP 1h, 0.25%); report section 5; `docs/strategies/sfp_research_round3.md:22, 424`.
- **Issue:** round 3 says "do not start the demo forward test". The owner approved it on 28 Nov
  (`core/config.py:283`), which is their right. But the bot's SFP on 1h with a single target is not in the
  report as "live": the 1h rows there use stepped exits and lost in both periods (−85.8R and −10.8R).
  The stop rules (−8R, 50, 100) are sound, but the expected result is negative.
- **Fix:** record the expected result and the reason for the exception in the status doc.

### M-10. Bot trades with no BloFin P&L vanish from the dashboard card, and the mirror must be on  (reviewer-read)

- **Where:** `services/blofin_demo_manual_mirror.py:1412-1435, 2370-2390`; `services/demo_lifecycle_resolution.py:346-351`;
  `core/config.py:585` (mirror off by default; the docs list it on for staging).
- **Issue:** bot closes are written with no P&L and result "open". P&L comes only from the mirror. If
  the mirror is off, lags, or fails, the trade is counted nowhere and the card does not say so.
  The write is once-only and does not check that the group is fully closed.
- **Fix:** count unverified bot rows in the coverage text; write only on a full close.

### M-11. Telegram daily, weekly and monthly figures are estimates  (reviewer-read)

- **Where:** `services/demo_daily_summary.py:112-122, 185, 197-211`; `services/demo_trade_telegram.py:259-271`.
- **Issue:** R and dollars come from entry, original stop and a flat 0.06% fee on both legs. Funding is
  left out and a limit target is charged the taker fee. Dollars are R × planned risk. Week and month
  win rate is wins ÷ all trades (breakeven counts as non-win), unlike the dashboard. Near-breakeven
  stepped exits can differ in sign from BloFin's figure. The daily page marks "≈".
- **Fix:** use BloFin net P&L when present; one win-rate rule everywhere.

### M-12. UI skip labels hide the real reason  (reviewer-read)

- **Where:** `frontend/src/lib/bot-reasons.ts:17-62`.
- **Issue:** `sfp_forward_test_stopped` matches `/stop/` and shows "Stop distance not allowed";
  `sfp_forward_test_start_missing` is unmapped; `autonomous_symbol_position_open` reads "Skipped by a
  safety check"; `daily_target` reads "Daily loss limit reached"; `insufficient_daily_loss_allocation`
  reads "budget used up", which it does not mean.
- **Fix:** add exact entries for these codes.

### M-13. A repeated reason can show the wrong skip reason  (reviewer-read)

- **Where:** `strategy_brain/records.py:219-221`; `strategy_brain/skip_reasons.py:45-47`.
- **Issue:** event id is made from setup, candidate, stage and reason, and a repeat is skipped. Scans with
  reasons A, B, A leave B as the latest, so the UI counts B.
- **Fix:** include the scan time in the id, or refresh the time of the existing event.

### M-14. A continuation that fails leaves no record  (reviewer-read)

- **Where:** `workers/watcher_paper.py:1690-1750`.
- **Issue:** retries are in memory. After the maximum, or a restart, only a log line remains.
- **Fix:** write a decision such as `continuation_failed` when retries run out.

## Low

- **L-1.** Reconcile may not run when no organisation has an enabled strategy or assignment
  (`workers/watcher_paper.py:626-667`). **UNVERIFIED**; check the idle path.
- **L-2.** If partial exits are switched off or the posture is disarmed while ladder trades are open,
  nothing manages them; the code only arms the kill switch (`governed_blofin_demo.py:2486-2496, 2521-2527`). Add a startup check for open ladder commands.
- **L-3.** The bot never cancels the backup stop; it relies on BloFin doing so on close (seen once, 26 Nov).
  If it did not, a stale size −1 reduce-only stop could hit a later position on that coin
  (`governed_blofin_exit.py:231-241`).
- **L-4.** Funding is always `None` on bot closes (`governed_blofin_exit.py:380, 535`). The daily loss
  budget leaves funding out, and the loss streak counter treats wins as losses (display only; **UNVERIFIED**).
- **L-5.** The BloFin order reads fetch one page of 100 rows with no paging
  (`governed_blofin_partial_exits.py:101-148`).
- **L-6.** A closed trade with no exit time fits no branch of the daily summary
  (`demo_daily_summary.py:253-262`); the loss-lock "display" figure uses the user's timezone, the budget uses UTC.

---

## Checked and found sound

- **4h-trend filter (`services/nested_htf_trend.py`, `governed_blofin_demo.py:1071-1105`).** Uses the last
  closed 4h candle (`fetch_closed_ohlcv` rejects forming candles), EMA-50 seeded and smoothed like the
  backtest's `ema()`; 150 candles make the seed's weight about 0.25%. An unknown trend or failed read
  skips (fails closed). `candidate.direction` is a `TradeDirection`, so the identity check is right.
  The skip reason is `nested_against_4h_trend`.
- **Nested detection.** Same 256-candle window as the backtest (`strategy_brain/assembly.py:96-102`); only
  closed final candles; entry only when `confirmed_index` is the last bar (`assessment.py:103,125`,
  `assembly.py:375`). Stage minimum N2 applies with the plan's own detector.
- **Backtest parity that holds:** stepped exits (TP1 0.75R, first-level TP2, 15% runner on a 5-candle
  closed-candle trail), break-even off on staging, taker fee 0.06%, 10 bps entry zone, fee rule
  (upper + stop) × 0.06% ≤ near-edge stop distance ÷ 5 (`demo_risk_v2.py:226`, `governed_blofin_demo.py:1546`),
  D-line minimum stop applied from the live fill quote (`:1294-1300`) and set to 1.5% in the staging table.
- **Sizing.** Contracts are floored to the lot, sized at the worst edge of the entry zone, and checked
  against minimum size and 5 USDT notional (`governed_blofin_demo.py:1498-1514`); risk is rechecked at claim
  time (`demo_risk_v2.py:93-105`). SFP uses the smaller of its percent and the grade risk, in both v2 and
  non-v2 paths. `risk_budget` is the actual size × stop distance.
- **Daily loss lock.** Charges gross losses per UTC day, reserves open risk, and charges a late-proven stop to
  the day it is recorded (`demo_lifecycle_resolution.py:125-175`; `demo_risk_v2.py:106-109`).
- **One position per coin.** Journal, pending BloFin entries and open positions are checked under a per-coin
  advisory lock (`autonomous_trading_guard.py:140-225`; `automated_paper_loop.py:367`).
- **Backup stop mechanics.** In-place amend, only tighten, never cancel-then-place; size −1 reduce-only tracks
  partial closes; synced under kill switch, pause and daily lock. Bot closes are reduce-only, sized to
  the venue, so a double fire cannot reverse the position. Kill switch, pause and loss lock block target
  closes but never a crossed stop.
- **Shutdown change.** The scan loop stops between scopes; the entry gate is checked once before any send;
  reconcile, exit and management are not gated; join budget fits Render's window.
- **Other fixes confirmed:** fresh fill quote (entry gate only, fails closed), startup refusal for ladder
  families without the backup stop, one failing command no longer stops the cycle, fee sign, late-close
  listing, contract/coin sizes in the journal.
- **Dashboard card.** Win rate is wins ÷ (wins + losses), consistent with journal stats; bot rows are
  re-verified (`blofin_demo_manual_mirror.py:2297-2319, 2406-2410`).
- **Skip persistence.** Kill switch, one-per-coin, stale evidence, daily loss, SFP forward test, D-line and
  Nested refusals come back as skipped proofs and are stored as decision events.
- **SFP forward-test rules.** Start date unset refuses entries; the start filter, join to the SFP
  strategy through the version, and the −8R / 50 / 100 replay are correct as written (the un-stop is M-8).

## What I could not check

- Any staging value: enabled strategies (46), the scan cap, whether assignments are in use, the mirror
  flag, and which coins have Nested 15m enabled. I did not call Render or read env values.
- What BloFin returns for a triggered size −1 stop, for partly filled and cancelled orders, and whether it
  cancels the backup stop on close.
- Whether the SFP strategies have `setup_type` SFP (the forward-test join depends on it).
- Which backend endpoint each frontend screen reads, so how many screens show the Autonomous stats figure.
- The live cycle time. H-2 gets worse as it grows.
- Real bot trades. The status note lists 7 trades, too few to compare live with backtest.
- No tests were run; I did not set up the audit database.
