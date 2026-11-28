# SFP spotter

Approved by Sofien on 28 Nov 2026. Three research rounds
(`docs/strategies/sfp_research_round1..3.md`) found no edge in the coded SFP
rules, so the bot does not trade SFP. Sofien trades SFP well by hand; the edge
is most likely in which setups he takes. The spotter collects his Take/Skip call
on every SFP setup the Watcher confirms, plus a simulated outcome, so the two
groups can be compared later.

**The bot never trades SFP.** `GOVERNED_DEMO_SFP_ENABLED` stays `false`; the
spotter places, changes and cancels no order.

## Flow

1. **Alert.** When an SFP scan records a `CONFIRMED` setup with a structural plan
   (Strategy Brain event, `strategy_brain/sfp_runtime/records.py`), the Watcher
   writes one `sfp_spotter_decisions` row and queues one Telegram message
   (`services/sfp_spotter.py`, hook `_queue_sfp_spotter` in
   `workers/watcher_paper.py`). It is sent like the demo trade pages: safety-alert
   code `sfp_spotter_setup` (a default code), the existing bot token and chat id,
   after commit, on the background thread. The user's `telegram_policy` is not
   read or changed. A setup older than its evidence window is not paged after a
   restart. Example:

   ```
   🔎 SFP setup · BTC long · 1h
   Swept: swing low 61,200 (tested 2×, 6 days old)
   Plan: entry 61,250 · stop 60,780 · TP 62,600 (2.9R)
   Would you take it?
   [Take] [Skip]
   ```

   Level type, number of tests (`significance.touches`) and age
   (`established_at` to the confirmation close) are shown only when the detector
   recorded them. The detector's level kinds are swing/range/equal highs and lows
   and HTF support/resistance; it does not label daily/weekly levels.

2. **Answer.** Presses arrive through the paper Telegram inbound path
   (`TelegramPaperActivation`, polling on staging), which accepts only the bound
   owner chat; the row must also belong to the bound organization. After **Skip**
   the message shows reason buttons (Against trend, No volume, Level too old/weak,
   Bad R:R, Other). Replying to the message stores a note (500 characters,
   redacted). Each press answers the callback and edits the message to show the
   choice. Presses are idempotent: a decision is a state, a reason is added once.

3. **Outcome.** Every alerted setup, taken or skipped, is simulated from public
   BloFin candles of its timeframe (`services/sfp_spotter_outcome.py`, run after
   the closed-trade review every 10 minutes): the entry fills only if a candle
   reaches it within 3 candles; then the first candle that reaches the stop
   (-1R) or the target (planned R) decides; a candle that reaches both counts as
   a stop; after 48 candles without either, the last close in R. `mfe_r` and
   `mae_r` cover the fill to the exit candle.

## Scanning

The spotter only sees setups from scanned SFP strategies. A `UserStrategy` with
`enabled = true` whose selected version is an approved, compiled
`swing_failure_pattern/v1` spec with `trigger_timeframe = 1h` is scanned
(`workers/watcher_paper_targets.py`). Enabling one is an owner action; this
change enables nothing. With `GOVERNED_DEMO_SFP_ENABLED=false` the governed demo
loop refuses SFP with `sfp_execution_plan_not_authorized` before any plan
(`services/governed_blofin_demo.py`, `_bound` and the plan builder).

The governed demo refusal applies when the worker's autonomous mode is
`blofin_demo` (staging). Mode `internal_paper` keeps its existing behavior:
it can simulate an SFP fill in the internal paper ledger (no venue call). Mode
`off` continues nothing. Scopes projected onto other markets
(`WATCHER_APPLY_STRATEGIES_TO_WATCHLIST`) are observation-only in every mode.

## Journal "SFP details"

On the Journal trade page, a trade tagged `sfp` (a tag `sfp`, or a strategy tag
naming SFP / Swing Failure Pattern) shows an optional **SFP details** section:
level type (daily/weekly high or low, POC, VAH/VAL, VWAP) with its timeframe,
age and number of tests; higher-timeframe bias; session and time (Tunis);
trigger (reclaim close, LTF break of structure, volume spike, retest); entry
timeframe; order type; why the stop and the target sit where they do; planned
R; management notes; and a one-line screenshot description (the in-app agent
reads text, not images). It is stored as JSON in `journal_trades.sfp_details`
(migration `a36journalsfpdetails001`), saved with
`PUT /journal/trades/{id}/sfp-details` (owner only; an empty form clears it), and
appended as owner notes when the in-app agent reads the trade
(`interactive_agent/recorded_trade.py`). It changes no venue fact and no order.
