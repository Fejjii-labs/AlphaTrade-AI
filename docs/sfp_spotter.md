# SFP spotter

Approved by Sofien on 28 Nov 2026. Three research rounds
(`docs/strategies/sfp_research_round1..3.md`) found no edge in the coded SFP
rules. Sofien trades SFP well by hand; the edge is most likely in which setups he
takes. The spotter collects his Take/Skip rating on every SFP setup the Watcher
confirms, plus a simulated outcome, so the two groups can be compared later.

**SFP forward test (approved by Sofien on 28 Nov 2026, demo only).** The bot
now trades SFP itself on the BloFin DEMO account as a small forward test, at
`GOVERNED_DEMO_SFP_RISK_PERCENT` (0.25%) of demo equity, and stops itself after
-8R, after 50 trades with a negative result, or at 100 trades
(`services/sfp_forward_test.py`; details in the "Current scope" section of
`docs/governed_blofin_demo_execution.md`). Sofien only rates each setup: the
rating never changes the bot's trade. SFP trades only while
`GOVERNED_DEMO_SFP_ENABLED=true` and `GOVERNED_DEMO_SFP_FORWARD_TEST_START` is
set; the spotter itself places, changes and cancels no order.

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
   Bot is taking it (0.25% risk).
   Would you have taken it?
   [Take] [Skip]
   ```

   The bot line comes from the same scan's governed demo continuation for that
   setup's candidate. When the bot does not take a confirmed setup it says why in
   plain words, e.g. "Bot is not taking it: the SFP forward test has stopped."
   (also: SFP trading is off, the daily loss limit is reached, the strategy is not
   in the bot's trading list, a trade on this coin is still open; anything else
   reads "a risk or safety check refused it"). The percent shown is
   `GOVERNED_DEMO_SFP_RISK_PERCENT`, or the normal risk per trade when that is
   smaller. What the bot did is stored on the row (`bot_action`, `bot_reason`,
   `bot_risk_percent`, migration `a38sfpspotterbot001`); rows from before the
   forward test have none and show no bot line. The usual "Demo trade opened /
   closed" pages still come for the trade itself.

   Level type, number of tests (`significance.touches`) and age
   (`established_at` to the confirmation close) are shown only when the detector
   recorded them. The detector's level kinds are swing/range/equal highs and lows
   and HTF support/resistance; it does not label daily/weekly levels.

2. **Rating.** Presses arrive through the paper Telegram inbound path
   (`TelegramPaperActivation`, polling on staging), which accepts only the bound
   owner chat; the row must also belong to the bound organization. Take and Skip
   are a one-tap rating ("Would you have taken it?"); each press answers the
   callback and edits the message to show the choice. Presses are idempotent: a
   rating is a state. Skip-reason buttons and note replies were removed with the
   forward test: an old reason button answers "This button is no longer valid.",
   and a reply goes to the agent like any other message. Reasons and notes stored
   before stay on the row and are still shown.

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
(`services/governed_blofin_demo.py`, `_bound` and the plan builder); with it on,
the forward-test stop rules run next, before any plan. When the autonomy settings
use a selected strategy list, an SFP strategy must be in it, or the loop refuses
it with `autonomous_strategy_mismatch` before these checks.

The governed demo path applies when the worker's autonomous mode is
`blofin_demo` (staging). Mode `internal_paper` keeps its existing behavior:
it can simulate an SFP fill in the internal paper ledger (no venue call), and
the spotter message then says the bot is not taking it on the demo. Mode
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
