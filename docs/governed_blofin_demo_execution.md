# Governed BloFin demo execution

This integration permits automatic **demo entries** from an approved compiled
strategy's genuine Watcher `CONFIRMED_SETUP` Candidate. Real trading remains
permanently disabled. No network orders were submitted during implementation;
all execution acceptance here uses simulated venue responses and a disposable
local PostgreSQL database.

`tests/test_governed_blofin_demo.py` passes all 20 focused cases on the combined
Agent/execution branch, including actual durable Agent reads and turns. The
existing internal-loop and supervisor regressions pass all 21 cases. Ruff checks,
strict mypy on the 13 changed production modules and diff checks pass. These
results do not establish real staging acceptance.

## Canonical authority and evidence

The flow remains Watcher → Candidate → ActionEligibility → deterministic sizing
and risk → immutable canonical TradePlanRevision → exact hash authorization →
durable reservation/claim → fenced dispatch → venue fill reconciliation →
Journal → learning attribution → read-only Agent explanation. The explicit
operator arm authorizes the automatic demo continuation; generated Agent prose
and Telegram never authorize orders. Legacy order placement and mirror paths
remain tombstoned.

The demo worker checks current Read + Trade permissions, refuses withdrawal or
transfer permissions, verifies NET/cross and existing leverage 1, requires a
flat account, reads actual linear USDT instrument constraints and a venue-timed
quote under ten seconds old, and retains the canonical 20 bps cross-venue basis
limit. Quantity is rounded down in contracts using the venue contract value,
lot/minimum/maximum and conservative 1% equity risk / 10% notional caps including
fee/slippage allowances. Stops and targets use venue tick precision. Journal
size uses the corresponding base quantity; immutable fill facts retain contracts.

The quote's `observed_at` is the venue's order-book `ts`, not local receipt
time. At receipt it must be 0–10 s old on the local clock, so a local clock
behind the venue is refused as future dated. Right before eligibility the loop
reads the same GET-only snapshot again when the preflight book was received
2 s or more earlier by the local monotonic clock. Clock skew alone does not
trigger the re-read, because a re-read cannot fix it. The action window is the
demo book's `observed_at` + 10 s and no longer takes the scan quote's expiry;
the candidate and assessment TTLs still bound it, and the scan quote stays the
evidence price for the basis check. This loosening is demo-only and needs the
owner's explicit acceptance before merge.

An entry POST includes its exact approved stop and target as market TP/SL exits.
Dispatch authorization commits, then an ambiguous marker commits **before** one
POST. A final safety epoch, fence and plan TTL check runs after read preflight,
immediately before POST. The client never retries POST. A lost response or
restart only performs order-detail lookup by the durable client ID. An absent
order remains held; it never permits an automatic resend.

Neither acknowledgment nor planned price produces a fill or Journal trade.
Identity-checked fill history must have unique trade IDs, actual occurrence
timestamps, matching totals, sizes and prices. Fill fees are recorded in immutable
Journal event payloads and the receipt projection. Missing/mismatched protection
or an unavailable protection query preserves those real fill facts and activates
the persistent organization kill switch. This stops new risk; it does not close
or protect an already open position. Read reconciliation continues while that
kill switch is active and precedes the market scanning activation check, while
the scoped demo capability remains armed.

Protection is accepted only when pending TPSL evidence has the same durable
client ID, a TPSL ID, the correct instrument, opposite exit side, NET/cross mode,
approved trigger prices, market exit prices, adequate size and appropriate
creation time. The latest durable effect disposition is `DEMO_PROTECTED`,
`DEMO_PROTECTION_MISSING`, `DEMO_PROTECTION_UNAVAILABLE` or `DEMO_UNFILLED`.
Each immutable Journal fill event also records `demo_protection`. Unrelated
same-price protective orders do not count as protection.

Wire contracts were checked against the official
[BloFin MCP trading tools](https://github.com/blofin/blofin-mcp/blob/25d296062075329b743630cb9a969dfe09dd3a27/src/tools/trading.ts)
(order fields, contract size, order-detail and fill-history endpoints), with
response shapes cross-checked against the
[public API reference](https://github.com/Anonymous-fe/blofin-api-docs/blob/167da57aec7751207d6b53248d002435a397b234/index.md).
These are implementation references, not live venue acceptance. In particular,
attached TPSL client-ID lineage must be verified in staging before acceptance.

## Current scope (updated 28 Nov 2026)

The text above describes the first implementation. Since then the demo bot trades
autonomously on BloFin demo through Render staging. This section replaces the old
"restricted scope" list (audit M-16).

- **Strategies:** D-line and Nested trade on the demo. SFP trades on the demo only
  as a small **forward test** (approved by Sofien on 28 Nov 2026), behind
  `GOVERNED_DEMO_SFP_ENABLED` (refusal `sfp_execution_plan_not_authorized` while
  off; it was off on staging when this was written, see the flags table below).
  The research rounds (`docs/strategies/sfp_research_round1..3.md`) expect small
  losses, so:
  - **Risk:** SFP demo plans are sized at `GOVERNED_DEMO_SFP_RISK_PERCENT` (default
    0.25) of demo equity, never more than the normal risk per trade (the smaller
    applies; a grade the normal risk blocks stays blocked). This holds on risk model
    v2 (`demo_risk_v2.demo_family_risk`, re-checked at the claim) and on the older
    sizing paths. The plan records it as the calculation input `family_risk_percent`
    and in its notes ("SFP forward test: risk 0.25% of demo equity."), the Journal
    trade's notes repeat it, and the "trade opened" page shows "0.25% of equity".
    D-line and Nested keep the normal risk.
  - **D-line risk (approved by Sofien on 29 Dec 2026, demo only):**
    `GOVERNED_DEMO_DLINE_RISK_PERCENT` (unset or empty = no change). When set
    (0 < x <= 5), D-line demo plans are sized at the smaller of the normal risk per
    trade and this percent, on risk model v2 and on the older sizing paths. The plan
    records it as the calculation input `family_risk_percent` (formula
    `dline-demo-risk`), the claim re-checks it, the plan notes add
    "D-line: risk 0.5% of demo equity.", and the Journal trade's notes repeat it.
    Nested and SFP are unchanged. Set it on the paper worker only.
  - **Stop rules** (`services/sfp_forward_test.py`, checked before every new SFP
    demo entry): closed bot demo SFP trades opened on or after
    `GOVERNED_DEMO_SFP_FORWARD_TEST_START` are replayed in close order, each in R
    (BloFin's realised net P&L over the planned risk). SFP stops when the total
    reaches -8R or worse, when 50 or more trades are closed with a negative total,
    or at 100 trades (end of the test). New SFP entries are then refused with
    `sfp_forward_test_stopped`, and one Telegram page `sfp_forward_test_stopped`
    (a default safety code) says the result and trade count; an audit row keyed by
    the start date makes it one page per start date. The test stays stopped until
    the start date is changed. Without a start date every SFP entry is refused
    (`sfp_forward_test_start_missing`). Open SFP trades keep their stop and target;
    D-line and Nested are never affected.
  - The owner rates each setup in Telegram (`docs/sfp_spotter.md`).
- **Many trades, account reused:** the one-ALLOW-per-account limit is gone; the
  autonomous loop (`AUTONOMOUS_BLOFIN_DEMO_ENABLED`) takes new trades on the same
  account. Exits are reconciled per coin, so positions on different coins can be
  open together.
- **Margin and leverage:** isolated margin, the owner-configured leverage up to
  `GOVERNED_DEMO_MAX_LEVERAGE` (10). With `GOVERNED_DEMO_AUTO_LEVERAGE_WRITE_ENABLED`
  the app sets the leverage on BloFin and reads it back before the order.
- **Exits:** every entry carries its approved stop and first target as attached
  TP/SL. For families in `GOVERNED_DEMO_LADDER_FAMILIES` (needs
  `GOVERNED_DEMO_PARTIAL_EXITS_ENABLED`) the bot runs stepped exits (TP1 at
  `GOVERNED_DEMO_LADDER_TP1_R`, then structure targets and a runner) and keeps one
  whole-position **backup stop** resting on BloFin, moved with the bot's stop.
  Settings with ladder families and the backup stop off are refused at startup
  unless `GOVERNED_DEMO_LADDER_ALLOW_NO_BACKUP_STOP=true`.
- **Automatic close:** verified exit fills (stop, target, backup stop or partial
  exits) close the Journal trade automatically, with BloFin's realised net P&L and
  fees, release the risk reservation and charge the daily loss budget (gross losses
  per UTC day). Twelve candles later the trade review adds the best/worst price and
  a reason code.
- **Still true:** real trading is disabled (`ENABLE_REAL_TRADING=false`, demo host
  check in the client). Ambiguous submissions are never resent; an absent order
  stays held. Missing protection arms the kill switch. Reconciliation refuses an
  incomplete fill page. Do not delete execution history to reset anything.

## Staging flags (recorded 27 Nov 2026)

Values on Render staging, read from the services' environment on 27 Nov 2026. The
repo's defaults are in `backend/src/app/core/config.py`; these keys are listed in
`render.yaml` with `sync: false` (values live on Render only). Re-check on Render
before relying on them; update this table when you change one.

| Key | Worker | API | Meaning |
| --- | --- | --- | --- |
| `ENVIRONMENT` | staging | staging | Deployment environment |
| `ENABLE_REAL_TRADING` | false | false | Real money stays off |
| `EXCHANGE_MODE` | paper_exchange_demo | paper_exchange_demo | BloFin demo host only |
| `BLOFIN_DEMO_ENABLED` | true | true | BloFin demo connection |
| `GOVERNED_BLOFIN_DEMO_ENABLED` | true | – | Governed demo orders |
| `AUTONOMOUS_BLOFIN_DEMO_ENABLED` | true | – | Autonomous demo loop |
| `AUTONOMOUS_INTERNAL_PAPER_ENABLED` | false | – | Internal paper loop |
| `GOVERNED_DEMO_DATA_MODE_ENABLED` | true | – | Demo data mode |
| `GOVERNED_DEMO_AUTO_LEVERAGE_WRITE_ENABLED` | true | – | App sets leverage before an order |
| `GOVERNED_DEMO_SFP_ENABLED` | false | – | SFP paused |
| `GOVERNED_DEMO_DLINE_TIMEFRAMES` | 1h | – | D-line timeframes |
| `GOVERNED_DEMO_DLINE_MIN_STOP_DISTANCE_PERCENT` | 1.5 | – | D-line minimum stop |
| `GOVERNED_DEMO_NESTED_TIMEFRAMES` | 1h | – | Nested timeframes |
| `GOVERNED_DEMO_PARTIAL_EXITS_ENABLED` | true | – | Stepped exits allowed |
| `GOVERNED_DEMO_LADDER_FAMILIES` | nested | – | Families with stepped exits |
| `GOVERNED_DEMO_LADDER_TP1_R` | 0.75 | – | First take-profit in R |
| `GOVERNED_DEMO_NESTED_LADDER_TARGETS` | first_level | – | Nested TP2 rule |
| `GOVERNED_DEMO_LADDER_BREAKEVEN` | false | – | Break-even after TP1 off |
| `GOVERNED_DEMO_LADDER_BACKUP_STOP` | true | – | Backup stop on BloFin |
| `GOVERNED_DEMO_LADDER_RESTING_TARGETS` | false (default; not on yet) | – | Targets rest on BloFin as reduce-only limits (fill on touch) |
| `BLOFIN_DEMO_MANUAL_MIRROR_ENABLED` | true | – | Hand-placed demo trades in the Journal |
| `RETENTION_ENABLED` / `RETENTION_DRY_RUN` | true / false | – | Old scan data pruned |
| `DATABASE_DISK_LIMIT_MB` | 840 | – | Storage alert at 80% / 90% |
| `GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID`, `_USER_ID`, `_ACCOUNT_ID` | set | set | Scoped demo identity |

"–" means not set on that service (the code default applies).

## Staging activation procedure

The supervising session/operator owns deployment and activation. This change
sets no infrastructure or environment values. Review the deployed changes and
the registration PR's automatic CI gate before activation.

1. Record the deployed commit, healthy migration head, current kill-switch state,
   approved selected Nested versions and scoped execution account ID. As the
   authenticated organization owner, open **Settings → Account and system** and
   select **Set up paper account**. Copy the displayed account UUID for
   `GOVERNED_BLOFIN_DEMO_ACCOUNT_ID` below. This registers an internal PAPER/NET
   identity; registration does not activate demo execution, grant permissions,
   approve a strategy, or change credentials or risk/real-trading settings.
   The authenticated API is `GET /execution/accounts/paper` for status and
   `POST /execution/accounts/paper` with JSON `{}` for explicit setup. Tenant and
   owner IDs are resolved from the access token; do not supply IDs in the body.
   Repeated/concurrent setup returns the same UUID, including when a valid
   account already exists. Creation and its `execution_account_registered`
   audit event commit together. Disabled or multiple scoped accounts return
   HTTP 409 and require operator review; do not create/reset an account or delete
   execution history to bypass the one-ALLOW restriction. The normal paper
   continuation can resolve this identity after registration, but its existing
   eligibility, risk, authorization, permissions and kill-switch checks remain.
   Confirm no demo positions or pending orders exist. Keep access to the BloFin **demo**
   account UI throughout acceptance. Verify NET/cross and existing leverage 1
   using reads. A mismatch is a blocker; the worker will not change it.
2. Use the existing Read + Trade credential set already configured for the demo
   account through the existing secret-manager binding. No additional API key
   is required. Credential values must never enter logs, command output, tickets
   or this document. Keep the allowlisted demo REST host configured.
3. On the supervised paper worker, preserve the established staging dependency,
   public market evidence and read-only Binance origin settings. Set exactly:

   ```text
   ENVIRONMENT=staging
   EXECUTION_MODE=paper
   ENABLE_REAL_TRADING=false
   EXCHANGE_MODE=paper_exchange_demo
   BLOFIN_DEMO_ENABLED=true
   BLOFIN_LIVE_EVIDENCE_DEMO_ENABLED=true
   GOVERNED_BLOFIN_DEMO_ENABLED=true
   GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID=<existing scoped organization UUID>
   GOVERNED_BLOFIN_DEMO_USER_ID=<existing scoped user UUID>
   GOVERNED_BLOFIN_DEMO_ACCOUNT_ID=<existing enabled execution account UUID>
   WATCHER_PAPER_ORGANIZATION_ID=<same organization UUID>
   WATCHER_ORCHESTRATION_ENABLED=true
   WATCHER_PAPER_STAGING_ACTIVATION=true
   PERPETUAL_EVIDENCE_SOURCE=binance_usdm
   ```

   Preserve the API's established demo sync profile independently. Leave legacy
   scanner/scheduler flags off. This execution feature grants no Telegram or
   notification activation; retain the separately reviewed notification posture.
4. Start/restart the existing `python -m app.workers.paper_worker` process only
   after the normal staging Watcher preflight clears. Verify the observed unique
   worker identity, PostgreSQL lease/fence, fresh heartbeat, live evidence and
   correct tenant pin. An arm alone is not readiness. Natural setup confirmation
   is required; do not seed a staging Candidate or bypass detection/risk.
5. Observe the first confirmed eligible Nested setup. Keep a supervising operator
   present until order, actual fill, protection and Journal linkage are proven.
   If any protection/identity/permission/freshness check fails, use the rollback
   and exposure-management procedure immediately.

## Acceptance evidence

Capture redacted evidence for one command, with no credential or financial
account dump:

1. Watcher report references an actual confirmed assessment and Candidate with
   approved compiled/version hashes. Eligibility is current and the immutable
   plan uses `BLOFIN_DEMO`, `governed-blofin-demo/v1`, the correct account,
   contract unit/rules, basis evidence, risk allowance and protective prices.
2. Authorization matches the exact revision/hash. One durable claim, receipt,
   reservation and client ID exist. Dispatch fence/safety epoch are recorded.
3. BloFin demo UI/order-detail shows that same client ID, exchange order ID,
   direction and contract quantity. Acknowledgment alone is insufficient.
4. Actual fill-history trade IDs, contract quantities, prices, timestamps and
   fees exactly correspond to the immutable execution fill facts. The sum does
   not exceed the approved quantity. No internal simulated fill is present.
5. Pending TPSL evidence proves exact linked stop/target protection as defined
   above, with actual TPSL identity and adequate quantity. The effect records
   `DEMO_PROTECTED`; an unverified child client ID is a blocker to acceptance.
6. One open Journal references the same execution command, Candidate, assessment,
   strategy version and plan revision. Its actual base size, weighted entry,
   occurrence time and fees match the venue fills. Learning attribution uses
   `paper_exchange_demo`, separated from internal paper measurements.
7. Ask the Agent to explain that execution with its recorded command identity.
   Use `Explain paper execution <command UUID>`. It reports demo status, actual
   recorded fills, the latest recorded protection observation,
   Journal/learning linkage and any restriction without inventing PnL or a close.
8. Restart the worker and repeat the read/Agent explanation. IDs, unique fill
   count and Journal count remain unchanged; no second entry POST occurs.
   Activate the scoped kill switch and verify read reconciliation remains
   available while new entries are refused. Do not clear a protection-failure
   kill switch merely to resume trading.

The supervising session records real staging results separately. Mock tests,
this document and API-key permission sync do not prove a natural demo fill.

## Rollback and existing exposure

1. Activate the organization/global kill switch through the established
   authenticated confirmed control. This immediately blocks new dispatch.
2. Inspect the actual demo position and its pending protective orders in the
   BloFin demo UI. If protection is missing or cannot be verified, the supervising
   operator must place/verify an appropriate demo protective exit or close the
   demo exposure in that UI under the acceptance authorization. Confirm the
   position is flat before removing residual protective orders. Do not assume a
   kill switch cancels entries, closes positions, or repairs protection.
3. Preserve command, client ID, reservations, fill/Journal/learning evidence and
   audit history. Continue read reconciliation while the worker demo capability
   remains armed and the kill switch prevents new risk. An unresolved order
   lookup is an operator hold; do not resend it or discard its reservation.
4. When existing exposure is verified safe/flat and evidence is preserved, stop
   the worker, set `GOVERNED_BLOFIN_DEMO_ENABLED=false`, and restore its previous
   paper profile (`EXCHANGE_MODE=paper_internal`, `BLOFIN_DEMO_ENABLED=false`).
   Restore previous Watcher arm values or keep both false. Keep
   `EXECUTION_MODE=paper` and `ENABLE_REAL_TRADING=false`. API demo read sync may
   retain its separately configured profile and the existing stored credentials.
5. Keep the kill switch active pending review. This version leaves the recorded
   demo Journal open after a manual venue exit because actual exit reconciliation
   is outside its scope. Do not use the synthetic paper-close endpoint to claim
   a realized demo result or activate a second account as a reset workaround.

## Resting stepped-exit targets (`GOVERNED_DEMO_LADDER_RESTING_TARGETS`, off by default)

Audit H-2 (2026-12-01): the ladder checked each target once per worker cycle against the last
price and closed at market, while the backtest fills a target the moment the 1-minute high or
low touches it. A wick between two cycles filled in the backtest and not live (targets missed,
stops hit). With the flag on, each pending target leg also rests on BloFin as one reduce-only
**limit** order at the leg price for the leg's unfilled size (client id `pe<20 hex>r<leg>n<attempt>`).

- Placed by the step after the entry fills, next to the whole-position backup stop. Idempotent:
  a live `r<leg>` order is never placed again; a restart reads the orders by client id.
- A fill is read like any close and recorded as that leg's `target` fill, so the break-even move,
  the exit proof and the journal see each partial close. A leg with a live resting order is never
  also closed at market.
- A crossed stop, a closed ladder or a flat position (backup stop fired) cancels the live resting
  orders first; the exit proof needs none left pending. Break-even and the trail move only the
  stop; resting targets stay.
- Total resting size never exceeds the venue position. The kill switch, worker pause and daily loss
  lock do not stop placing them (they only reduce the position).
- If placing fails the bot pages (`resting_target_place_failed`) and that leg falls back to the cycle
  check. At most 3 resting orders per leg, then the cycle check.
- Not yet exercised on the BloFin demo. Before turning it on, with Sofien: on a small SOL demo
  position, confirm that (1) a reduce-only limit rests next to the `size -1` backup stop, (2) a
  touch fills it and `fills-history` shows the fill under the `r` client id, (3) cancel-order removes
  it, and (4) a backup-stop close leaves no pending `r` order (or that the bot cancels it).
  Watch Telegram for `resting_target_place_failed` / `resting_cancel_failed`.

## Owner "Close now" for open bot ladder trades (requested by Sofien, 3 Dec 2026)

Closing a bot ladder position by hand on BloFin puts a closing order without the bot's client
id on the coin: the step holds (`unexplained_order`), the kill switch arms and the journal exit
stays held. "Close now" makes the bot close it with its own order instead.

- Bot page, owner only (never a trader member; a guest sees only a local simulation on two sample
  trades, `OpenBotTradesSimulation.tsx`, which makes no request): "Open bot trades" lists the open
  ladder trades of the configured governed demo account, each with "Close now", plus "Close all
  bot trades". Each asks for confirmation. API: `GET /autonomous/demo-trades`,
  `POST /autonomous/demo-trades/{command_id}/close`, `POST /autonomous/demo-trades/close-all`.
- The request is durable intent, an audit event on the execution command
  (`demo_close_requested`, resource `governed_demo_close`); a second request while one is open is a
  no-op. No migration: the same pattern as the manual demo cancel request.
- On its next cycle, only when the BloFin position equals the record and the request has sends
  left, the ladder step cancels the trade's own resting targets (and does not rest them again while
  the request is open; while it waits on a mismatch they stay live), then sends ONE reduce-only
  market close for exactly the recorded remainder (client
  id `pe<20 hex>cn<attempt>`, one past the highest `cn` attempt seen; past `cn999` the request is
  refused, `owner_close_ids_exhausted`). The fills are recorded as `stop` fills with the reason
  `owner_close` (position exit evidence). A close still live, or with an unknown send outcome, is
  read back by client id and never doubled; a partial fill is completed by the next attempt for
  the remainder only.
- **Protection never stops.** When the owner close sends nothing in a step (position mismatch, a
  target that will not cancel, attempts used up), the normal step runs in the same call: a crossed
  stop closes (on a mismatch, never more than BloFin holds), reached targets close, and the backup
  stop is placed if missing and only tightened. A leg whose resting order the owner close just
  cancelled is never also closed at market that step (it may have filled during the cancel). After
  a send, or a send that raised, no other close goes in that step, but the backup stop is still
  placed if missing. Resting orders an owner close cancelled (`demo_close_targets_cancelled`) never
  count toward the 3-attempt resting limit.
- Attempts are per request: every send of that request BloFin accepted (`demo_close_sent`, one
  per client id) or that raised (`demo_close_send_failed`). At 5 the request is refused (`owner_close_attempts_exhausted`); a mismatch or an uncancellable target lasting 5
  minutes refuses it too. The 5 minutes run from the stored `demo_close_stuck` event (`state: started`,
  recorded once per spell; `state: cleared`, recorded when a close is sent again, ends it), so a
  worker restart does not reset them. A step that sends nothing does not end a spell. A request
  may start 3 spells; the next one refuses it (`owner_close_stuck_repeatedly`).
  A refusal records `demo_close_refused` and pages once
  (`owner_close_refused`); the owner can ask again after fixing the cause.
- The kill switch, the worker pause and the daily loss lock do not stop it (it only reduces the
  position). While the worker is paused no reconcile runs at all, so the close goes on the first
  cycle after resume. The operator holds (`unexplained_order`, `unexplained_fill`,
  `order_shape_unexpected`, a refused fill), a position lineage mismatch, an unreadable entry and
  an unmanageable ladder refuse it the same way.
- BloFin cancels the backup stop when the position closes (checked 26 Nov 2026). If one still rests
  once the owner close's fills are recorded, the ladder closed and the position flat, the step
  cancels it (`POST /api/v1/trade/cancel-tpsl`, our `bs` id only; not yet exercised on the demo; a
  failure pages `backup_stop_cancel_failed`). The exit proof waits while any TP/SL is still
  pending. This is the only backup-stop cancel path.
- `cn<attempt>` is reserved for owner closes: the bot's own target (`t`), resting (`r`) and stop
  (`x`) ids never use it, and each kind counts its own attempts. Any `cn` order of the trade is
  read as an owner close (explained, never `unexplained_order`).
- The journal closes from BloFin's own fills as usual. With a request open, the step first folds
  the close's fills into the record; the exit reason is `verified_blofin_demo_owner_close` only when
  a closing fill is a recorded fill of our own `cn` order (unless BloFin's stop also filled), so a
  hand close without our id is never labelled the owner's. The closed Telegram page reads
  "Exit: closed by the owner (Close now)".
- The kill switch is never switched off by any of this: an operator turns it off (Risk page, or
  `POST /risk/kill-switch/deactivate`) once the trades show closed.
- Demo only: it needs demo partial exits on (which require the demo exchange mode and real trading
  off); otherwise the request is refused (`demo_partial_exits_disabled`).
