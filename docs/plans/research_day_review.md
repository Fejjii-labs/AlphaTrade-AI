# Plan: Research section, phase 1 — "Day review"

Branch `claude/research-day-review`. Written before the code, as `AGENTS.md` asks.

**Request.** Sofien approved the design on 3 Dec 2026: Research becomes one left-panel
section (`/research`, already in `navigation-config.ts`) with three tabs,
**Day review | Ideas | Results**. This plan covers phase 1:

- **Results**: the current Research lab page (`ResearchLab.tsx`, data from
  `research-lab.json`), moved under the tab unchanged.
- **Ideas**: phase 2. The tab shows a short "coming soon" note only.
- **Day review**: built here.

**Deviations from `AGENTS.md`, to review with the diff.**
- The task named this file `docs/plans/research_day_review.md` (not
  `YYYY-MM-DD-<topic>.md`) and asked for one implementation PR after the plan commit, with
  the owner's design approval of 3 Dec; no separate draft plan PR is opened and the
  Griller plan gate has not run. The PR is larger than ~400 lines (one feature: table,
  job, API, page); it is not merged or deployed by the agent.
- One other open PR (#601, `claude/live-balance-card`) also carries a migration, so this
  PR makes two open migration PRs. Whichever merges second must re-point its
  `down_revision` to the new head (no data is touched by either).

## Why
The owner wants to see, each day, every setup the bot saw, what it decided and what each
setup would have done, so he can judge the gates ("Good call" / "Bot was wrong") and later
turn a judgement into a pre-registered idea (phase 2). Today that information is spread over
`strategy_brain_setups`, their events and the Journal.

## What the page shows (Day review tab)
- **Top**: a day picker (default today, UTC), filters (coin; strategy family Nested / D-line /
  SFP; outcome traded / turned down / never confirmed) and a summary line:
  "151 setups · 25 reached the final check · 1 traded · taking all eligible would have made +X R".
- **Per coin**: a day overview candlestick chart (15m / 30m / 1h / 4h buttons). Every setup of
  the day is a marker coloured by outcome: traded green, turned down orange, never confirmed grey.
- **Setup panel** (side panel on desktop, bottom sheet on phone) opened by clicking a setup:
  its own chart with the same timeframe buttons; entry, stop, TP1, TP2, TP3 as labelled price
  lines on every timeframe; markers for pattern start / impulse / pullback / confirmation,
  entry, each TP fill and the exit; the result in R (real if traded, simulated otherwise); the
  skip reason in plain words; "Good call" / "Bot was wrong" with an optional short note;
  a disabled "Turn into an idea" button (phase 2).
- **What if** table: the day's turned-down setups grouped by the gate that refused them,
  with the simulated result if that gate were off: stage 1 allowed, liquidation-buffer
  refusals, one trade per coin, 4h-trend filter, reward:risk minimum, SFP watch-only.
- "Fees are ignored in simulated results" and the ladder used are stated on the page.
- Charts: TradingView's open-source **Lightweight Charts** (`lightweight-charts`, pinned
  `5.0.9`, Apache-2.0) with a "Charts by TradingView" attribution link. Colours come from
  the theme tokens (light and dark); charts resize to their container, phone width included.

## Data sources (the bot's own records; nothing from TradingView)
- **Setups**: `strategy_brain_setups` + `strategy_brain_setup_events`
  (`db/strategy_brain.py`). A setup belongs to the UTC day of its `observed_at`.
  - *Dedupe*: each setup is usually stored once per strategy version. Rows are merged on
    `symbol + timeframe + direction + observed_at + stage`; the kept row is the most advanced
    one (traded > has a decision > confirmed > other).
  - *Outcome*: **traded** = a Journal trade is linked (`journal_trade_id` or a
    `paper_trade_opened` event); **turned down** = confirmed but not traded;
    **never confirmed** = never reached `CONFIRMED`. "Reached the final check" = has a
    `paper_decision` (or traded).
  - *Skip reason*: `strategy_brain/skip_reasons.setup_skip_reason` on the latest
    `paper_decision` event; shown in plain words with the app's existing labels
    (`frontend/src/lib/bot-reasons.ts`, extended with the SFP spotter wording).
    A confirmed setup with no decision reads "not evaluated by the bot".
  - *Plan*: entry / stop / targets from the first `CONFIRMED` event's payload (Nested and
    D-line: `entry`, `stop`, `targets`; SFP: `trade_plan`). Pattern markers from the
    detector indices (`anchor_index`, `impulse_index`, `pullback_index`, `confirmed_index`
    relative to `event_index`, on the setup's own timeframe).
- **Real results**: the linked Journal trade: `net_pnl / planned_risk_amount` when both are
  known (after fees), else the price move over the planned stop distance; open trades show
  as open.
- **Candles**: Binance USD-M futures public klines (`/fapi/v1/klines`) through the same
  allowlisted read-only client and process-wide rate gate the watcher uses
  (`market_contracts/adapters/http.ReadOnlyHttpGetClient`, `market_data_futures_base_url`).
  No BloFin call, no key.

## Simulation contract (must match the live bot)
Computed in the worker for every deduped setup that has a plan, with the **current live
ladder read from `Settings` at job time** (staging today: `GOVERNED_DEMO_LADDER_FAMILIES=nested`,
`GOVERNED_DEMO_LADDER_TP1_R=0.75`, `GOVERNED_DEMO_NESTED_LADDER_TARGETS=first_level`,
`GOVERNED_DEMO_LADDER_BREAKEVEN=false`). The settings used are stored with each review and
shown on the page.

- **Targets and legs reuse production code** (`services/automated_paper_loop.py`):
  Nested with `first_level` -> `first_level_ladder_legs` with `htf_swing_levels` of the last
  256 closed trigger candles before the entry (TP1 15% at `tp1_r` R; TP2 50% at the first of
  the measured move and the 4x-chart swings; TP3 20% at the next; 70% at TP2 when there is no
  TP3; 15% runner). Nested with `measured_move` and SFP in the ladder families ->
  `structure_ladder_legs` (SFP TP3 needs the live level evidence, which is not stored: it
  merges into TP2, as live does when no level is found). D-line -> its own detector targets
  with the spec's fractions (`dline_ladder`, default 15/50/20 + 15 runner). A family not in
  `GOVERNED_DEMO_LADDER_FAMILIES` (except D-line) trades one target for the whole position,
  as live.
- **Entry**: a market fill at the open of the first 5-minute candle at or after the
  confirmation candle's close (live: the demo book price read right after that close).
  Live checks repeated: entry must lie between the stop and the first target, else the setup
  is "not simulated: price already past the plan".
- **Path**: 5-minute candles. In each candle the stop is checked first, then the targets in
  order (a target is a limit fill at its price; a stop fills at the stop, or at the candle's
  open when price gapped through). A stop move takes effect from the next candle.
- **Break-even after TP1** only when `GOVERNED_DEMO_LADDER_BREAKEVEN=true` (at the entry; fees
  ignored). **Runner**: once no target is pending, the stop trails the lowest low (long) /
  highest high (short) of the last 5 closed candles of the setup's own timeframe, never
  loosening (`partial_exits/runner.trail_runner_stop`, same rule id and lookback as live).
- **R** = sum of leg fraction x price move / initial risk (|entry - stop| at the actual
  entry). **Fees and funding are ignored** (stated on the page).
- **End of data**: candles are read up to 3 days after the day ends (or now). A trade still
  open at the last candle is marked **open** at that candle's close.
- Not reproduced (documented on the page and in the PR): venue tick rounding, BloFin
  lot/minimum-size merges of legs, slippage, and the live gates themselves (the review shows
  what the recorded decision was; the what-if assumes only the named gate is removed).

## What if, per gate
Each turned-down setup is mapped from its recorded reason code to one gate:
`nested_stage_below_minimum_on_demo` -> stage 1; any `*liquidation*` code -> liquidation
buffer; `autonomous_symbol_position_open`, `demo_prior_entry_requires_reconciliation`,
`blocked_portfolio_conflict`, `open_journal` -> one trade per coin;
`nested_against_4h_trend` -> 4h trend; any `*reward_risk*` code -> reward:risk minimum;
`sfp_execution_plan_not_authorized`, `sfp_forward_test_*` or an SFP setup never evaluated ->
SFP watch-only. Per gate: setups refused, simulated, wins, losses, open, total R. Only the
recorded refusal is known: another gate might also have refused the setup.

## Tables (additive migration `b9dayreview001`, after `b8lossreview001`; no drops)
- `research_day_reviews`: one row per organization and UTC day (`unique(organization_id, day)`):
  `computed_at`, `final`, `sim_version`, `ladder` (JSON settings used), `summary`, `setups`,
  `what_if` (JSON), `setup_count`, `candle_source`.
- `research_setup_feedback`: the owner's verdict per setup (`unique(organization_id,
  setup_key)`): `day`, `setup_key` (hash of the dedupe key), `verdict`
  (`good_call` / `bot_wrong`), optional `note` (<= 280 chars), `user_id`, timestamps.
- `scripts/fresh_start_purge.py` classifies them (reviews: purge with the setups; feedback:
  keep, like the SFP spotter labels).

## Job schedule (worker, never per request)
Hooked into the paper worker's existing 10-minute trade-review cadence
(`workers/watcher_paper._review_closed_demo_trades`), for the configured bot organization
only (`GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID`), never a guest sandbox. Each cycle:
- **today**: recomputed when its row is older than 1 hour (incremental: a setup whose stored
  simulation is closed and whose inputs are unchanged is reused, so only new and still-open
  setups read candles);
- **past days** (up to 7 back): computed after the UTC day closes, then refreshed hourly while a
  simulated trade is still open, and marked `final` once nothing is open or 3 days have passed;
- at most 2 days per cycle; a failure logs and never raises. Re-running in the same hour writes
  nothing; the same inputs give the same stored result.

## API (owner only, tenant-scoped; reads stored results plus candles)
- `GET /research/day-review?day=YYYY-MM-DD` — the stored review with the owner's feedback.
- `GET /research/day-review/candles?symbol=&timeframe=&start=&end=` — 15m/30m/1h/4h candles
  (<= 500) from the same Binance USD-M read-only path, cached briefly in-process.
- `PUT /research/day-review/feedback/{setup_key}` — `{verdict, note}`; `DELETE` clears it.
All use `OwnerDep`. Nothing places, changes or cancels an order, changes a bot setting, calls
BloFin or sends Telegram.

## Guest demo sandboxes
`/research` is added to the guest allowlist for GET only; every write under `/research` is
refused by the guest gate, and the feedback route also refuses by the DB-backed tenant flag.
A guest gets a deterministic **sample day** built in code (synthetic candles from a fixed
seed, synthetic setups, simulated with the same code) — never real data, no Binance call.

## Test plan
Backend: dedupe (two strategy versions -> one setup, most advanced kept); outcome
classification; simulation on hand-made candles (TP1 -> TP2 -> runner trail; stop before
TP1; still open at the end of data; break-even on/off; gap through the stop; price past the
plan); ladder built through the production functions; gate mapping and what-if totals;
job idempotency (second run in the hour writes nothing; same output; past day final);
owner-only access (trader refused); tenant scoping; guest gets the sample and is refused
feedback writes (gate and route); migration safety test.
Frontend: tabs (Results unchanged, Ideas note), filters and summary, setup panel (price lines,
skip reason, feedback buttons, disabled idea button), empty / loading / error states, chart
attribution; Lightweight Charts is mocked in unit tests.
Gate: `scripts/ci-local.sh` against `alphatrade_test_audit`.
