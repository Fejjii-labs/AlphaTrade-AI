# Internal paper stop / target exit monitor

Canonical internal paper trades stay open until something calls
`POST /paper-plan/close`. Open exposure then keeps blocking new Nested
entries once it reaches 5% of equity. This monitor closes those trades when a
later closed candle touches the stop or the target.

## Scope

Included:

- `plan_authority=canonical`
- `execution_venue=PAPER_INTERNAL`
- `execution_policy_version=paper-internal-entry/v1`
- one target with quantity fraction 1 and a disabled runner
- journal status `OPEN` with a recorded entry price and entry time

Excluded, and never updated here:

- manual BloFin demo trades (`manual_demo_test`, `BLOFIN_DEMO`)
- governed BloFin demo trades (`governed-blofin-demo/v1`)
- paper-validation plans and any plan with a runner or more than one target

No exchange write endpoint is added. Real-money trading stays rejected.

## Flags

The enabled flag defaults false. Dry-run defaults true. `render.yaml`
declares both keys with `sync: false` (Fable audit I5) so the worker's
dashboard lists them, but it sets no value: an unset key keeps these defaults.

| Setting | Environment variable | Default |
| --- | --- | --- |
| `paper_exit_monitor_enabled` | `PAPER_EXIT_MONITOR_ENABLED` | `false` |
| `paper_exit_monitor_dry_run` | `PAPER_EXIT_MONITOR_DRY_RUN` | `true` |

`PAPER_EXIT_MONITOR_ENABLED=false` does not read candles and does not write.
Production refuses `paper_exit_monitor_enabled=true` at startup. Staging and
local may arm it. Removing `PAPER_EXIT_MONITOR_DRY_RUN` leaves dry-run on, so
it cannot start internal-paper closes. Live closes require an explicit
`PAPER_EXIT_MONITOR_DRY_RUN=false` in addition to the enabled flag. Dry-run
logs `paper_exit_monitor_would_close` and does not call the close service.
A closer passed into the cycle is not used while dry-run is on. The refusing
closer is installed instead, so a dry-run branch cannot submit a close.

The component is attached to the existing paper worker
(`python -m app.workers.paper_worker`) and uses that worker's poll interval
(`WATCHER_PAPER_POLL_INTERVAL_SECONDS`). It is not a second service.
Each pass still runs the clock check and the account equity stop sweep, but a
trade's candles are read only when they can have changed: once after each
close of the trade's timeframe (20 s settlement gap), whenever a close retry
is pending, and at least every 5 minutes as a safety net. The candle adapters
are built once per worker and reused; fetched bars are dropped every pass.

A close that fails waits out an exponential backoff (capped at 1 h); an
identity conflict (for example `learning_venue_mode_conflict`) is
**quarantined** at the maximum wait. While any trade is only waiting, the pass
status is `backing_off`: the exit-monitor heartbeat in `/health/paper-worker`
shows `activation_state=backing_off` and `last_error_code=close_quarantined:<n>`
(or `close_backoff:<n>`). A quarantined trade stays `OPEN` and keeps its
`max_open_positions` slot, so it pages once per quarantine streak
(`close_quarantined`, warning) instead of a `degraded_repeat` every 15 minutes.

Attachment happens only after the disarmed-worker check, and only when the
enabled flag is true. A disarmed staging worker does not construct the
monitor when `PAPER_EXIT_MONITOR_ENABLED` is true. `run_configured_exit_monitor`
and the cycle return `disarmed` before opening a session or loading candles
in that case, and also when the flag is false. The flag stays default false.
This record does not arm it.

## Decision

For each open trade the monitor loads closed candles with
`fetch_closed_ohlcv`, the same call the strategies use. The adapter is chosen
from the trade, not from a separate monitor setting:

- Live Binance evidence (`evidence_is_live` and venue `binance`, or source
  family `binance_usdm_futures_public`) reads Binance USD-M public candles,
  including `BTCUSDT` `15m`. This is the source the live watcher uses. When
  `perpetual_evidence_secondary_source` is Bybit, that read keeps the
  failover pair instead of pinning Binance alone.
- Live Bybit evidence reads the Bybit USDT perpetual adapter.
- Replay or mock evidence stays on the replay fixture. Tests and backtests
  use that path.
- The process default `perpetual_evidence_source=replay` does not hide a live
  trade. On staging, a trade with no stored identity also uses Binance USD-M.
  A process that is already configured for a live source, including failover,
  keeps that source when the trade has no stored identity.

It walks bars that start at or after the entry boundary. The first bar whose
range touches a level is the exit. A later page is evaluated 5 seconds after
the oldest bar's start, past Binance's public REST settlement guard. Asking
again at that exact close makes the guard reject every page size, so a short
first page would never reach an older entry. Bybit's post-close grace is 0
seconds, so the same 5-second clearance is used for every source. Bybit kline
requests pass `end` equal to the evaluation time in milliseconds. Omitting
`end` returns only the latest window, so the cursor cannot walk back to an
older entry. A Binance regional, ban, or rate-limit failure on a paper trade
discards any Binance pages already read and restarts the walk on the
configured Bybit secondary. One series is one venue. A second switch, or a
page whose bars are not that venue, returns no bars and the trade stays
open. The venue that supplied the series is stored on the journal close
payload as `exit_evidence.candle_venue`. The same fields are logged as
`paper_exit_monitor_candle_venue_switch` with the journal trade id, the
from venue, the to venue, and the timeframe. A close that uses Bybit
fallback candles is still a paper close. `candle_series_block` thresholds
are unchanged: a fetch that still returns no bars is `leading_gap`.

- Long: stop when low is at or below the stop; target when high is at or above
  the target.
- Short: stop when high is at or above the stop; target when low is at or
  below the target.
- Both levels in one bar: exit at the stop. The journal evidence records
  `same_bar_assumption=stop_first`.
- Fill price is that level, or the open when the bar opens through the stop.
  Costs are the plan's fee, funding, and slippage
  allowances. The internal-paper plan records those allowances as zero, so the
  existing exact-price model is unchanged.
- Exit time is the bar's `interval_end`, the time the closed bar made the
  touch knowable.
- A trade opened at bar close has `entry_time` equal to that bar's
  `interval_end`. The journal stores that bar end, not the watcher clock.
  A stored time a few seconds after the boundary is treated as the boundary.
  The fill bar's `interval_start` is earlier, so it is not eligible. The next
  bar, whose `interval_start` equals the entry boundary, is the first bar
  that can exit the trade. A touch inside the fill bar does not close the
  trade. A fill recorded deeper inside a bar still skips that bar, because
  its range is not known to have printed after the fill.
- A bar that opens through the stop exits at that open
  (`same_bar_assumption=gap_through_open`). A touch that does not gap fills
  at the stop or the target. Both levels in one bar, without that gap, still
  exit at the stop.
- If the fetched history does not reach the entry, the trade is left open.
  That missing stretch at the start of the series is a refusal
  (`leading_gap`), not a stop or target evaluation.

Closed bars are not evaluated when the series is gapped, stale, or missing
its start. `candle_series_block` is the check. A leading gap means the
earliest closed bar starts after the trade's entry, so the candles do not
reach back to the fill. An internal gap is a closed bar whose length is
not exactly one timeframe, or a later closed bar whose `interval_start` is
not the previous bar's `interval_end`. Stale means there is no closed bar,
or the newest closed bar ended at least one full timeframe before
evaluation. The monitor does not invent the missing bars. The trade stays
open. The pass counts `refused`, logs `paper_exit_monitor_candles_unusable`
with reason `leading_gap`, `gap`, or `stale`, and the report status is
`degraded` with error `candles_unusable` when that is the only failure.
A loader that reports `covers_entry` false is the same leading-gap refusal.

On each run, a trade whose stop or target was already crossed in an earlier
closed bar is closed at that historical bar. The close is idempotent:
`paper-exit-monitor:{command_id}` is the close key, and a second pass replays
the same journal event. Two overlapping cycles, including two processes,
take the lifecycle lock before the status check (`lock_execution_lifecycle`:
the advisory key, then `SELECT … FOR UPDATE` on PostgreSQL). The waiter
re-reads the row. The same key replays. A different key on a trade that is
already closed raises `already_closed` and does not write a second close.

## Journal

The write is `ExecutionService.close_canonical_paper_plan`, the same method
`POST /paper-plan/close` uses. The HTTP body cannot set the monitor identity.

The trade's `exit_reason` is `stop_hit` or `target_hit`, and `exit_time` is
the crossing bar's end. The CLOSE lifecycle payload also stores:

- `exit_channel`: `PAPER_EXIT_MONITOR`
- `exit_actor`: `paper_exit_monitor`
- `exit_evidence`: bar times, OHLC, source event id, content hash, level, and
  the same-bar assumption
- `exit_origin`: `live` or `backfill`, from
  `downtime_is_historical_backfill`. Downtime is the gap from the crossing
  bar's end to this evaluation. Exactly 24 hours
  (`HISTORICAL_BACKFILL_AFTER`) is a backfill. A shorter gap is labelled
  live, including a bar that ended on the previous UTC date and is processed
  after midnight. A naive timestamp is a backfill. The October 6
  reconstruction is the 24-hour case: the close is journaled, and it does
  not move the breakers.
- `calibration_sample`: `eligible` on a live close and `excluded` on a backfill

A fresh live close of a `paper-profile-isolated` plan uses the same
profile-close note as any other profile close. The note is called with the
bar's end, so it advances the consecutive-loss streak and syncs the daily
lock for the day the bar closed. Fresh means the bar is not older than the
paper loss cooldown (`paper_signal_cooldown_after_loss_seconds`, default
3600 seconds) and not older than one candle of the trade's timeframe.
Equality with either bound still notes. A winning close still notes at the
bar's end, including one processed after midnight.

A losing close that is labelled live, and that is older than the cooldown
or older than one candle, does not call that note. The bar clock would
write a pause that has already expired, or a daily lock on the previous
UTC day. The close stays journaled with `exit_origin=live`. The path raises
`paper_exit_stale_loss` (alert and audit only). Since AT-ADR-152 it does not
arm the kill switch; AT-ADR-128's arming is superseded. Writing the breakers
at the current database time was the other option and is not used. A replay
does not ask again. A zero result does not alert.

A backfill is journaled and does not call that note, so it does not move
the streak or the daily lock, and it is not an ADR-109 calibration sample.
A backfill with a net loss raises the structured alert
`paper_exit_backfill_loss` (alert and audit only, `refusal=none`). Since
AT-ADR-152 it does not arm the kill switch; AT-ADR-127's arming is
superseded. A winning or zero backfill does not alert. Noting the loss onto the
live streak or the daily lock was the other option and is not used, because
those figures are dated from the old bar and do not block today's entries.
This path does not insert a calibration row for a live close either: the
walk-forward fold is not known here. Both alerts are audited as the system.

The one loss rule that arms the kill switch is the account daily equity
stop (AT-ADR-152): stop equity more than
`ACCOUNT_EQUITY_STOP_THRESHOLD_PERCENT` (default 10, accepted range above 0
up to 50) below the 00:00 UTC baseline. `render.yaml` pins it at `"10"` on
the API and the worker, so every Blueprint sync re-applies 10 and a
dashboard edit cannot loosen it (#439). Traders cannot change it in the app. Stop equity is `default_account_balance` plus all-time realized
PnL plus the unrealized PnL of open legacy positions. Canonical open paper
trades carry no unrealized mark yet, so for them the stop is effectively
realized-only until a mark feed exists (https://github.com/Fejjii-labs/AlphaTrade-AI/issues/437); such marks must then obey the same
freshness bound. The baseline and every check use that one function; the risk-settings timezone does not enter it. Each
exit-monitor pass snapshots the baseline and enforces the stop for every
account with a breaker row, on the trusted database clock, in dry-run too.

It fails closed and arms on: unreadable equity (`equity_unreadable`); an
open position whose row is older than
`ACCOUNT_EQUITY_STOP_MARK_MAX_AGE_SECONDS` (default 900), a stale mark
(`equity_stale`); or a baseline from an earlier day after
`ACCOUNT_EQUITY_STOP_BASELINE_GRACE_SECONDS` (default 900) past midnight
with no recent reading to carry (`baseline_stale`). Each sweep stores its
reading as the account's last one. When the first check of a UTC day comes
after the grace window, the last reading before 00:00 UTC becomes that day's
baseline if it is at most `ACCOUNT_EQUITY_STOP_BASELINE_CARRY_SECONDS`
(default 3600, 0 turns this off) old, and the drawdown is judged against it
as usual. Each carry writes a `risk_warning` audit row
(`resource_type=account_equity_stop_baseline`,
`action=equity_stop_baseline_carried`) and the log line
`account_equity_stop_baseline_carried`, both with `baseline_source=carried`,
`last_reading_at`, `last_reading_age_seconds` and `carry_cap_seconds`. A breach
on that check arms with kill-switch source
`account_equity_stop_carried_baseline`, and the stored reason names the
reading. The paper
sweep does not carry across a `default_account_balance` edit. An older or
missing reading still arms the switch; that page and the stored reason say
it was a missed snapshot, not a measured loss (kill-switch source
`account_equity_stop_missed_snapshot`), and the reason gives the last reading's
time and age, or says there was none. The governed demo stop
(`demo_risk_v2.py`, venue equity, `daily_stop_pct`) follows the same rules.
It is checked in each Watcher cycle's reconcile, and once more inside a
cycle as soon as a scan ends on a new UTC day. When the demo equity read fails
(an error, or no usable equity), nothing is judged and nothing arms: each demo
entry reads equity again and is refused `demo_equity_unverified`. The worker
logs `demo_equity_unreadable` and counts the failure in a durable per-account
runtime-status row (`demo_equity_read:<account_id>`); a usable reading resets
the count. It pages `demo_equity_unreadable` (mandatory) when today's baseline
is overdue (past the grace window), saying until when a good reading can still
carry the last reading from before midnight (inclusive of the cap, as the carry
is), or after 3 failed reads in a row whatever the baseline. The one-hour page
cooldown is kept in that row, so a worker restart or a second process does not
page again within the hour. This differs from the paper stop on purpose: the
paper sweep reads stop equity from the database, and an unreadable reading
there arms the switch (`equity_unreadable`); a demo read is a venue call that
can fail transiently, so it never arms, and entries are refused instead. A row that was never
snapshotted (`day_start_on` NULL) seeds its baseline without tripping. The audit row is
`kill_switch_triggered` with `resource_type=account_equity_stop` and
`reason=ACCOUNT_DAILY_DRAWDOWN`, carrying cause, baseline, equity, drawdown
and threshold percents, and `baseline_source`, `last_reading_at`,
`last_reading_age_seconds` and `carry_cap_seconds`. The switch arms at most once per UTC day, is armed
as the system, and only a human deactivation clears it.

The automated paper loop also refuses new entries (`breaker_active`) while
any breaker row's baseline is for an earlier UTC day past the grace window,
so entries stay guarded if this pass stalls. Each successful sweep writes
the `controlled_runtime_status` row `account_equity_stop_sweep`.
`GET /health/paper-worker` raises `account_equity_stop_sweep_missing` or
`account_equity_stop_sweep_stale` when that row is absent or older than
`ACCOUNT_EQUITY_STOP_SWEEP_STALE_AFTER_SECONDS` (default 900), and a sweep
that raises sends `account_equity_stop_sweep_failed`. A breaker row with no
matching execution account is never swept; the entry gate ignores it and
each sweep sends `account_equity_stop_orphan_breaker_rows` (6 h cooldown).
These are mandatory Telegram safety codes. Changing
`default_account_balance` in risk settings leaves today's baseline
unchanged: checks on that day keep using the balance inside the baseline
(`day_start_balance`), and the new balance enters at the next UTC day's
snapshot. Each edit writes an `account_equity_stop_baseline` audit row per
account; it does not clear the kill switch.

This stop is the only loss rule that halts trading. The profile breaker's
peak drawdown latch, daily-loss pause and consecutive-loss pause were
removed (AT-ADR-152); their figures are still recorded but do not refuse
entries. The streak and daily-lock notes above only move those figures.

| Setting | Environment variable | Default |
| --- | --- | --- |
| `account_equity_stop_threshold_percent` | `ACCOUNT_EQUITY_STOP_THRESHOLD_PERCENT` | `10` |
| `account_equity_stop_baseline_grace_seconds` | `ACCOUNT_EQUITY_STOP_BASELINE_GRACE_SECONDS` | `900` |
| `account_equity_stop_baseline_carry_seconds` | `ACCOUNT_EQUITY_STOP_BASELINE_CARRY_SECONDS` | `3600` |
| `account_equity_stop_mark_max_age_seconds` | `ACCOUNT_EQUITY_STOP_MARK_MAX_AGE_SECONDS` | `900` |
| `account_equity_stop_sweep_stale_after_seconds` | `ACCOUNT_EQUITY_STOP_SWEEP_STALE_AFTER_SECONDS` | `900` |

A human close leaves those fields unset.

A cycle that raises, or that returns `degraded` (candle failure, close
failure, or a refused gapped, stale, or leading-gap series), logs the
structured warning `paper_exit_monitor_cycle_degraded`. The warning carries
`failed` when the cycle raised or the report counted errors. A refused
series sets `refused` and does not set `failed`. The worker stays up. The
flag is not turned on by that warning.

Before candles are read, the worker compares its wall clock with database
`now()`. An exchange server time supplied by the caller must agree as well.
A missing trusted time, or a gap larger than
`paper_exit_monitor_max_clock_skew_seconds` (default 15), refuses the cycle
with status `refused` and raises the structured alert `paper_exit_clock_skew`.
No close is attempted.

Degraded or refused cycles that continue for
`paper_exit_monitor_degraded_alert_after_seconds` (default 900, maximum
3600) raise the structured alert `paper_exit_degraded_repeat`. One cycle
does not. A healthy cycle clears the count. The count is stored on the
`controlled_runtime_status` row `paper_exit_degradation`, so a restart
continues the same streak instead of starting from zero. The alert is a
paper-alert row, an audit row, and a Telegram message, not only the log
line `paper_exit_monitor_alert`.

| Setting | Environment variable | Default |
| --- | --- | --- |
| `paper_exit_monitor_degraded_alert_after_seconds` | `PAPER_EXIT_MONITOR_DEGRADED_ALERT_AFTER_SECONDS` | `900` |
| `paper_exit_monitor_max_clock_skew_seconds` | `PAPER_EXIT_MONITOR_MAX_CLOCK_SKEW_SECONDS` | `15` |

Neither value is set in `render.yaml` or in a deployed environment. The
monitor flags stay default false.

## Arming gates

The monitor is not attached, and `run_configured_exit_monitor` returns
`refused` before any database or candle read, unless
`watcher_paper_poll_interval_seconds` is not longer than the smallest entry
in `paper_signal_allowed_timeframes`. A longer interval, or a timeframe list
that cannot be read, refuses with `cycle_interval_exceeds_timeframe`. An
interval equal to that candle is still allowed.

The after-loss cooldown (`paper_signal_cooldown_after_loss_seconds`) no
longer gates arming (AT-ADR-152, R6; replaces that part of AT-ADR-129). It
refuses no trade anywhere, so `0` is a valid setting and arms.
`consecutive_loss_cooldown_invalid` is no longer emitted.

The same two checks refuse `resolve_autonomous_mode` when either autonomous
flag is set. Production still refuses those flags, and both monitor flags
stay default false. These checks do not arm anything.

A refusal at boot is written to the `paper_arming` runtime-status row.
`GET /health` and `GET /health/paper-worker` both show `arming_refusal`
(`refused`, `reason`, `source`). One deduplicated Telegram alert uses the
code `arming_refused`. A disarmed reboot deletes leftover `paper_arming`
and `paper_exit_monitor` rows, so an old armed heartbeat cannot page as
stale and an old refusal cannot stay on `GET /health`. That delete is the
only database write on the disarmed path. It does not attach the monitor
and it does not write a new arming row. A database failure is logged and
the process still returns disarmed.

## Heartbeat and Telegram

Each watcher cycle of the paper worker writes a `paper_worker` heartbeat on
`controlled_runtime_status`. A disarmed worker does not open the database,
so it does not write that row. `GET /health` reports the row.
`GET /health/paper-worker` is the external check: it reports `fresh`,
`stale`, or `missing`, and a stale or missing heartbeat raises one deduped
Telegram alert.

The exit-monitor thread writes a separate `paper_exit_monitor` heartbeat.
`GET /health/paper-worker` reports that thread as `fresh`, `stale`,
`missing`, or `disabled`. `disabled` means the thread is not attached, and
it does not alert. `stale` or `missing` means the thread is attached and
then died or hung, and that raises its own deduped Telegram alert. An
autonomous-loop boot refusal still marks `paper_arming` as `refused`. It
does not delete the exit-monitor heartbeat and it does not report that
attached thread as `disabled`. The watcher heartbeat can stay fresh while
this one does not.

`GET /health/paper-worker` also includes `kill_switch` with `active`,
`source`, and `since` for the organization pinned by
`WATCHER_PAPER_ORGANIZATION_ID` (or the global setting). Without a pin it
reports `active: null, source: "unscoped"` instead of any other tenant's
switch. The free-text reason is not included. No secret and
no P&L amount are included. Telegram HTTP sends wait at most 5 seconds.

Kill-switch activation, backfill-loss, stale-loss, worker and exit-monitor
heartbeat gaps, and paper stop/target exits from the monitor use the same
Telegram path (mandatory loss and kill-switch codes always; heartbeats and
stop/tp on by default). ``TELEGRAM_SAFETY_ALERT_ALLOWLIST`` is add-only for
optional extra codes. ``degraded_repeat``, clock skew, and ``arming_refused``
stay in structured logs and ``GET /health/paper-worker`` only. Setup
notifications and policy-controlled paper alerts use the separate outbox path.

The governed BloFin demo daily summary (``demo_daily_summary``, opt-in like the
open and close pages) is queued once per organization per UTC day by the
worker's governed demo reconcile: only after a reconcile that started at or
after 00:15 UTC and read the venue for every pending command (no reason code
containing ``unavailable`` or ``unreadable``), so closes and take-profit fills
from just before midnight are recorded first. Read from the database only, it
lists the previous day's opens, take-profit legs filled per level, final closes
with gross R and net R, and positions open at the end of the day; no currency
amount. A quiet day still sends. An audit row per day
(`demo_daily_telegram_summary`), written under a PostgreSQL advisory lock with
a 5 second `lock_timeout`, keeps a restart or an overlapping worker from
sending it again. Venue events for that day that are recorded after the summary
was queued are not re-sent. A day that gets no summary during the next UTC day
(worker down, or the venue unreadable all day) is skipped, not sent later. A
failed send is logged and not retried. See `app/services/demo_daily_summary.py`.

Governed BloFin demo trades page on open and on final close only when
``TELEGRAM_SAFETY_ALERT_ALLOWLIST`` lists ``demo_trade_opened`` and
``demo_trade_closed`` and the bot token and chat id are set. Like every
safety-alert code, ``TELEGRAM_ALERTS_ENABLED`` does not gate them; when they
are not allowlisted nothing is queued. The open page has symbol, strategy
(name and version from the plan), timeframe, direction, actual entry, plan
stop, and R per planned target. The close page has the exit reason and the
final R. Both R values are gross: from prices against the immutable plan
stop, before fees and funding; the final R uses the size-weighted average
exit price. Net P&L is shown only when the Journal has stored it (governed
demo closes do not store it today). Each partial take-profit fill and stop move
is recorded in `position_exit_events` (not as a Journal lifecycle event),
counted in the daily summary, and listed with any stop moves under "Exits" on
the Journal trade page (`exit_events` on `GET /journal/trades/{id}`). A
stepped-exit trade also gets one ``demo_trade_update`` message (a default code;
Settings -> Alerts "Take-profit and stop updates", default on) per ladder step
that records a new take-profit fill (TP1, TP2, ..., partial fills, the runner
closing at its trailing stop) or a stop move (break-even after TP1; a trailing
move only once it is at least 0.25R from the last messaged stop). A fill and a
move in the same step make one message. The message is queued in the step's
transaction only when a fill id or move key first enters `position_exit_events`,
so a replay or restart sends nothing again. Dollars use the BloFin fill price and
size with fees estimated at the taker rate; R is over the whole position's
plan-stop risk. Never for a guest sandbox. See
`app/services/demo_ladder_telegram.py`. Only the reconciler that writes the lifecycle
resolution queues the close page, so competing reconcilers page once.
Pages are queued with the reconcile commit and sent at most once on a
background thread: a failed send is logged and not retried, and a page still
waiting when the process is killed is lost. The worker cycle does not wait on
Telegram.

``daily_loss_limit_reached`` (a default code) pages once per organization per
UTC day, the first time the daily loss budget refuses a new BloFin demo entry:
its planned loss is larger than what remains of the budget after realized and
reserved loss (``daily_loss_limit`` in the demo pre-check, budget
``max_daily_loss``; ``insufficient_daily_loss_allocation`` in the risk-model-v2
check, budget ``equity * daily_stop_pct``). Internal paper refusals do not page.
The page cannot tell whether any budget remains, so it says neither that trading
stopped nor that smaller entries will pass. Like every
loss-protection page it carries no P&L amount. It reports an observed refusal,
so it is queued on the background thread without waiting for the scan's
commit, and it never changes the scan. ``daily_locked`` stays display only
(AT-ADR-152); the 10% account equity stop keeps its own kill-switch page. The
once-a-day dedup is per process, so a worker restart on the same day can page
again. A failed send is not remembered, so the next refusal that day tries
again.

Telegram safety sends use the existing `telegram_bot_token` and
`telegram_chat_id`. Kill-switch and loss-protection pages never include a
secret or a P&L amount. Stop and target exit pages include symbol, timeframe,
direction, outcome (stop-out or take-profit), and R only. A repeated dedup key
inside the alert cooldown does not send again.
Telegram is attempted only after the database commit. If that commit rolls
back, the dropped page is logged at error. A kill-switch page is not sent
when its activation rolls back.

Kill-switch activations from the manual route, the global setting, the
account daily equity stop, the other breaker and demo-protection paths, and a
fail-closed read use that same redacted, deduplicated Telegram path. The
free-text reason is not copied. No P&L amount is included. A committed
activation is marked unsent in the same transaction, in a savepoint, one
row per organization. A failed bookkeeping write, including two concurrent
first inserts of the same slot, does not roll the activation back. The
component key is `k` plus the full organization UUID hex. The column is
64 characters so that key is not truncated. The first write of that full-hex
row marks that organization's 31-hex key and its legacy `paper_kill_switch`
row sent, so those leftover rows are not pending. Readers still load them
when they carry the current activation and the full-hex row is not present.
If Telegram fails, or the process stops before the send, the next worker boot
retries that version. `GET /health/paper-worker` schedules the same retry
after the response, in a worker thread, at most once per 60 seconds per
version. A poll does not start that thread when no unsent page is visible,
when the only unsent rows are older than the current activation (or a later
full-hex row is no longer active), or the 60 second limit is still open. A
poll of that route does not send during the request. A version already sent
is not sent again.
