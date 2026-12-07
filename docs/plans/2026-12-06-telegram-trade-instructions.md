# Telegram trade instructions plan (6 Dec 2026)

Owner request: Sofien, 6 Dec 2026, relayed in the orchestrator's task for this
session (not Sofien's own message in this session). He asked for Telegram to be
read **and** write: he types a trading instruction in his bound Telegram chat and
the bot executes it on the BloFin **DEMO** account. He said "you can start
implementing this"; the orchestrator relays that as approval to build, so code
starts on this branch right after this plan (AGENTS.md "Plans" normally waits for
Griller GO; that wait is skipped on the owner's word and recorded here). Nothing
is merged, deployed, or switched on by the agent. Demo only: the live BloFin key
stays read-only with no order path (`.cursor/rules/20-trading-safety.mdc`).

His requirements, summarized:

- "Take it now" trades: `long ETH now, stop 3120, 1R risk`.
- Standing instructions: `when ETH hits 3180 long, stop 3120`, and conditional
  ones: `when BTC reaches 98,500 short, but only if volume slows down / no huge
  pump`. The bot watches, executes when the condition happens, and keeps him
  updated in Telegram.
- **No confirmation tap.** His message is the confirmation. The reply carries a
  one-tap **Cancel** (undo), never a "confirm".
- **Latency is the top priority**: adopt every route that reduces it.

## 1. Findings that shape the design (verified in the repo, 6 Dec)

1. **Inbound today is polling, every 15 s.** `TelegramPaperRuntime.run_cycle`
   (worker thread, `app/telegram_activation/runtime.py`) delivers the outbox,
   then calls `getUpdates` with `timeout: 0`, then the supervisor waits
   `WATCHER_PAPER_POLL_INTERVAL_SECONDS` (default 15). Worst-case inbound
   latency is ~15 s.
2. **The webhook router exists but is not mounted**, and the staging activation
   profile refuses webhook mode on purpose:
   `controlled_telegram_projection` requires `TELEGRAM_INBOUND_MODE=polling`
   and `_paper_staging_market` requires an empty `TELEGRAM_WEBHOOK_SECRET`.
   Telegram also refuses `getUpdates` while a webhook is set, so a webhook
   would move *all* inbound (agent chat, SFP spotter Take/Skip, enrollment) to
   the API service.
3. **The API service has no BloFin demo credentials** (`render.yaml`: they are
   on the paper worker only). Executing from a webhook on the API would need
   either a credential change on the API service (Sofien's approval gate) or a
   hop back to the worker.
4. **Bot demo trades run through the canonical execution protocol**
   (`GovernedBloFinDemoLoop`): plan → approval → claim (`PaperPlanClaimService`,
   which holds the kill switch, safety epoch, demo risk v2 caps, daily loss and
   one-entry rules under lock) → `VenueSubmitDispatcher.attempt_governed_demo_send`
   → `reconcile_pending` (ladder, backup stop, journal, trade Telegram pages).
5. **That protocol only accepts plans with Candidate lineage.** The
   `trade_plan_revisions` CHECK constraints allow plan authority
   `canonical` / `paper_validation` (both need strategy, setup and Candidate
   ids) or `manual_demo_test` (BTC only, one target, a web confirm, 5%
   notional / 1% loss test caps). `reconcile_command` reads plans through
   `_envelope_by_revision`, which returns nothing unless
   `plan_authority = 'canonical'` with a canonical lineage row. A Telegram
   instruction has no Candidate, so it **cannot reach the bot's ladder
   management without a protocol extension** (section 5, decision D1).
6. **The governed send already costs ~7 sequential signed GETs** before the
   POST (`GovernedBloFinDemoProvider.submit` → `snapshot`: balance, position
   mode, instrument, margin mode, leverage, tiers, book), and `BloFinClient`
   opens a new `httpx.Client` per request and throttles to 5 req/s. That is the
   latency floor for a market entry today (estimate below).
7. **BloFin trigger orders (docs.blofin.com, read 6 Dec):**
   `POST /api/v1/trade/order-algo` with `orderType=trigger`, `triggerPrice`,
   `triggerPriceType` (default `last`), `orderPrice=-1` for market, and
   `attachAlgoOrders` (`tpTriggerPrice`, `tpOrderPrice`, `slTriggerPrice`,
   `slOrderPrice`, ...). Cancel: `POST /api/v1/trade/cancel-algo`
   (`instId`, `algoId`/`clientOrderId`, `orderType`). Read:
   `GET /api/v1/trade/orders-algo-pending` and `/orders-algo-history`
   (`orderType` required; states `live`, `effective`, `canceled`,
   `order_failed`). The docs list the demo host
   `demo-trading-openapi.blofin.com` but **do not say whether demo supports algo
   orders**: UNKNOWN until a demo call is made (Sofien's credentials; the agent
   has none and makes no venue call). The demo public WebSocket is
   `wss://demo-trading-openapi.blofin.com/ws/public` (channels `candle1m`,
   `trades`, `tickers`; `ping` every <30 s; the server drops a silent socket
   after 30 s).
8. Bot ladders enter **without** attached TP/SL ("BloFin does not document how
   an attached TP/SL is sized once the position is partly reduced"); the backup
   stop and resting targets are bot-managed reduce-only orders.

## 2. Instruction lifecycle

Telegram text → **parse** to an exact structured instruction (deterministic
grammar; LLM fallback in phase 3) → **validate** against every existing rule →
**arm immediately** → reply with the exact armed plan (coin, side,
entry/trigger, stop, TP ladder with the $ amount next to each R, risk in $,
expiry) and one **Cancel** button → status messages: watching → triggered /
condition met → entered (with total latency) → TP / stop / close (the existing
demo trade pages) or expired / cancelled with the reason.

States: `armed` → `triggered` → `entered` → `closed`, or `cancelled`,
`expired`, `refused`, `failed`. Every transition is a row update plus an audit
event; a terminal state never re-opens.

The row is the source of truth (second review). A met level runs one
compare-and-set UPDATE `armed` → `triggered` (unexpired) before any entry; a
watcher that loses it sends nothing. Cancel and expiry also move from `armed`
only, so a cancel that loses the race answers "Too late to cancel, it already
triggered" and the trade is managed like any bot trade. Watches live in memory,
so each cycle that holds the Telegram lease (startup, or a replica taking the
lease over) reloads armed, unexpired rows it is not watching, with the guards
and arming time they were armed with. A row that cannot be watched again (feed
off, unreadable plan) becomes `failed` (`watch_lost`) and the owner is told
nothing was sent.

The demo feed and the watches run only in the Telegram runtime, only while it
holds the Telegram lease with the kill switch off; they stop on lease loss, kill
switch and shutdown (a replica without the lease watches nothing, so only the
lease holder can win the trigger CAS). The executor is also built inside the
Watcher session's projection, where it is never started. A triggered
entry must reach its claim and its send within 60 s of the trigger; later it
aborts and fences its command. A row still `triggered` 120 s after its trigger
had its entry interrupted: the claim made under `telegram-instruction:<id>` and
its venue send decide it. An order that went out is adopted (`entered`; the
governed loop owns it). A command never dispatched is fenced with the existing
`fence_proven_unsent` before the owner is told nothing was sent. An authorized
or ambiguous send is resolved by client id once the venue-absence window after
the plan's expiry has passed (adopted if BloFin shows it, else released as
venue-absent and the owner is told); an unreadable venue is asked again next
cycle. Stuck rows are read oldest first, page by page.

## 3. Latency routes

| Route | What | Budget (target) | How measured |
| --- | --- | --- | --- |
| R1 inbound | Long-poll `getUpdates` (`timeout` 20 s) on a dedicated inbound thread in the worker's Telegram runtime, instead of the 15 s cycle. Telegram answers a held long poll as soon as a message arrives. | receive ≤ 0.3 s after send (was ≤ 15 s) | `received_at` − Telegram `message.date` (1 s resolution) logged per update |
| R2 parse | Deterministic grammar, no LLM. | < 5 ms | `parsed` stage timer |
| R3 level | Plain level instructions rest on BloFin as a trigger (algo) order with stop attached, so the fill happens on the exchange. | fill at the venue, independent of our worker | venue fill time − trigger time from the algo history read |
| R4 conditions | BloFin public WebSocket candles; evaluate on each candle close. | ≤ 2 s after the close | close timestamp → `condition_met` stage |
| R5 now | Order placed from the inbound handler, no worker cycle; persistent HTTP client; reply after the send. | ack ≤ 2.5 s (governed preflight floor, finding 6) | stage timers below; total in the "entered" message |

Stage timers on every instruction (stored on the row and logged as one
`telegram_instruction_latency` event): `received`, `parsed`, `validated`,
`armed`, `order_sent`, `order_acknowledged`, `filled`.

**R5 fast path** (`TELEGRAM_TRADE_FAST_PATH_ENABLED`, off by default): a
background thread on its own demo client keeps the governed snapshot reads warm.
The account group holds everything that can change out of band (key
permissions, NET mode, margin mode, leverage-info for every listed coin in one
batch GET, positions, pending orders and TP/SL, USDT balance; 8 GETs, 7 of
them concurrent) every 1.5 s, usable under 2.5 s from the start of the reads
(the send's own reuse rule is 3 s). Public contract terms and position tiers
are read every 120 s, usable under 300 s, and again at once when the margin
mode changes. The demo WebSocket `books5` channel supplies the book when it is
under 2 s old and deep enough for the risk-sized quantity (else one REST book
read). The same checks build the same `DemoVenueSnapshot`; the send keeps the
provider's 3 s reuse rule and 10 s POST staleness rule. Any stale group, or a
check failing on warm reads, takes the full read path; a planner refusal on
warm reads is checked once more on a fresh full read before the owner is told;
the claim's BLOCK stays final. A rate-limit (429) or authentication error backs
off 2 s doubling to 60 s, and the fast path falls back meanwhile. The warm
thread and the feed run only in the Telegram runtime while it holds the lease
with the kill switch off (section 2). A keep-warm GET every 20 s keeps the order
client's pooled connection open. Measured with a request counter: one POST per
"now" message (was 11 GETs + 1 POST, plus 2 GETs for the risk budget). Cost
while on: about 5 GETs per second on the demo account (8 every 1.5 s, plus
contract terms). In-process on the test database the entry took ~0.24 s to
acknowledgement (snapshot 11 ms, claim ~125 ms, dispatch ~100 ms; venue
simulated); on staging add one demo POST round trip (~0.3 s measured earlier).

### Deviation from the requested design: R1 is long polling, not a webhook

The task asked for a webhook on the API service. Findings 1–3 make that
slower and riskier here than long polling: (a) a webhook disables `getUpdates`
for the whole bot, so the agent chat, SFP spotter buttons and enrollment would
all have to move to the API process, reversing the staging activation profile;
(b) the API has no demo credentials, so a "now" trade would either need a
credential change on the API (approval gate) or a hop back to the worker,
which costs the latency the webhook saved. A held long poll returns the update
as soon as Telegram has it, so the receive latency is the same as a webhook.
The webhook path stays as it is (unmounted) and can be revisited if execution
ever moves to the API.

## 4. Grammar (deterministic fast path)

Case-insensitive; commas and `k` suffix accepted (`98,500`, `98.5k`); `@` and
`at` mean the same; words in any order after the side and coin.

```
<side> <coin> now [sl|stop <price>] [tp <price>...] [risk <x>R | risk $<n>] [exp <dur>]
<side> <coin> [@|at|when hits] <price> sl <price> [tp ...] [if vol slows] [if no pump|no dump]
                                      [on <tf> close above|below] [risk ...] [exp <dur>|exp eod]
list
cancel <coin> | cancel all
```

- `side`: `long|buy` or `short|sell`. `coin`: letters, mapped to `<COIN>-USDT`.
- A stop is mandatory: without it the reply asks for it; nothing is armed.
- `risk 0.5R` = half the configured risk per trade; `risk $50` = a dollar cap.
  Either may only lower the configured risk, never raise it (more is refused).
- `exp 4h|30m|2d|eod`; default end of the UTC day.

## 5. Execution design and decisions

**D1 (needs Griller + Sofien): how a Telegram trade enters the canonical
protocol.** Recommended: a new plan authority `owner_instruction`, with the
instruction row as its lineage (no Candidate, no strategy approval), built at
demo risk v2 sizing, approved on channel `TELEGRAM` by the bound owner, and
claimed through the unchanged `PaperPlanClaimService` (kill switch, epoch,
risk v2 caps, daily loss, one entry per coin). `reconcile_pending` and
`_envelope_by_revision` then accept that authority, so the existing ladder,
backup stop, journal and trade pages manage the position. This changes three
CHECK constraints on `trade_plan_revisions` (drop and re-create, so the
migration carries `# destructive-ok`) and the plan schema literal, all in
single-owner hot files and the core execution protocol, so it is its own PR.
The alternative (an owner-authored Watcher strategy family that mints a
Candidate when the instruction triggers) reuses everything unchanged but waits
for Watcher cycles and Binance evidence, which defeats the latency goal.

**D2: level instructions.** If demo supports `order-algo`, a plain level
instruction rests on BloFin as a `trigger` order with the stop attached
(`attachAlgoOrders.slTriggerPrice`), `orderPrice=-1`. Cancel = `cancel-algo`
then a read of `orders-algo-pending`/`history` until the order shows
`canceled` (or is absent). When the trigger fills, the position is handed to
the ladder (D1) and the attached stop is replaced by the bot's backup stop. If
demo refuses `order-algo`, plain levels fall back to route R4 (our own feed)
and the reply says so. A level more than the sane distance away is refused.

**D3: "now" trades.** Built and sent from the inbound handler: one fresh
governed snapshot, demo v2 sizing at the configured risk (or less), claim,
send, read back. The reply is sent after the order is acknowledged.

**Persistent HTTP client.** `BloFinClient` gains an opt-in shared
`httpx.Client` (keep-alive) for the instruction path only; GET retry and the
"POST never retries" rule stay unchanged.

## 6. Conditions (phase 2)

Feed: BloFin demo public WebSocket on its own thread, `candle1m` (and the stated
timeframe) per armed coin, auto-reconnect with backoff, `ping` every 20 s.
Freshness per AT market-data rules: each candle carries `source=blofin_ws`,
`received_at`, `is_live`; the feed is **stale** when no message arrived for
10 s or the last closed candle is older than one interval + 5 s. Stale feed =
no trigger (the instruction keeps waiting; one "feed stale" message, then
"feed back"). Binance REST evidence for strategies is not touched.

Conservative defaults (settings, documented, parameters per instruction later):

- **"volume slows"**: mean volume of the last `N=3` closed candles is below
  `0.6 ×` the mean of the `M=20` candles before them.
- **"no huge pump / dump"** (counter-trend guard): for a short, block while
  the move from the low of the last `K=5` candles to the trigger candle close
  is larger than `X=2.5 × ATR(14)`; mirrored for a long.
- **"5m close above/below"**: the trigger fires on the first closed candle of
  that timeframe beyond the level, evaluated within ~1–2 s of the close.

## 7. Safety (in-memory and DB checks, no extra user step)

- BloFin demo host only, through the existing demo client and
  `core/exchange_safety.py`; anything else refuses. The live read-only client
  is not touched.
- Stop mandatory; side/stop/entry geometry valid; entry or trigger within
  `TELEGRAM_TRADE_MAX_DISTANCE_PERCENT` (default 8%) of the current price;
  stop distance ≤ `TELEGRAM_TRADE_MAX_STOP_PERCENT` (default 10%).
- Risk from the configured risk per trade unless the message sets less; never
  above. The claim's risk engine BLOCK is final; kill switch, daily loss lock,
  one position per coin and both trade caps (account cap and bot cap) apply
  through the unchanged claim.
- Every instruction has an expiry (default end of UTC day). `list`,
  `cancel <coin>`, `cancel all` work; cancelling a resting trigger cancels it on
  BloFin and reads it back.
- Idempotent: one row per (bot, Telegram update id) under a unique index; a
  re-delivered update never arms or sends twice. Cancel callbacks are
  idempotent.
- Audit: who (bound owner), what (raw text, parsed instruction), when, parser
  (`grammar` / `llm`) and the prompt id, version and SHA-256 when the LLM is
  used.
- Feature flag `TELEGRAM_TRADE_INSTRUCTIONS_ENABLED=false` (in `.env.example`).
  Not set on Render by the agent; Sofien enables it on staging after review.
- Only the bound owner chat is accepted (existing `TelegramPaperActivation`
  check). The kill switch pauses the inbound lane like today's cycle.
- Journal: strategy label "Telegram instruction"; messages keep $ next to R; no
  ids or jargon in Telegram text.

## 8. Phases and PRs

Phase 1 is split because of size and because D1 is a protocol change:

- **PR 1a (three stacked PRs `-core`, `-store`, `-intake`; see Deviations)**:
  flag and settings; parser; validation; instruction store (new table,
  additive migration); list / cancel / expiry; Cancel callback; Telegram texts;
  latency stage timers; the inbound hook in `TelegramPaperActivation`; the
  long-poll inbound lane. The hook arms nothing unless an executor is wired,
  and no executor is wired in this PR, so with the flag on the bot answers
  "trading from Telegram isn't switched on yet" and arms nothing.
- **PR 1b (stacked)**: D1 protocol extension + "now" trades + journal label.
- **PR 1c (stacked)**: D2 BloFin trigger orders + cancel read-back.
- **Phase 2**: WebSocket feed + conditions (section 6).
- **Phase 3**: LLM fallback via `ModelRouter`, tier B model, prompt file
  `backend/prompts/telegram_trade_instruction.txt` with `# prompt-id` /
  `# version` header; its output goes through the same validation and never
  bypasses it. Only a message that reads as an order (one side, a listed coin,
  a price, and no question or musing words) reaches the model; anything else
  goes to the chat agent. Each field of the model's answer is checked on its
  own (side as written, coin on the list and in the message, plain decimals the
  owner wrote, "now" only with a now word) and the structured instruction is
  built directly; no model text is spliced into the grammar.

## 9. Tests

Parser (many phrasings, bad ones), validation (geometry, distance, risk caps,
expiry), store idempotency and transitions (Postgres), list/cancel/expire,
controller routing (bound chat only, SFP spotter callbacks still routed,
non-instruction text still reaches the agent), demo-only refusal, kill switch
and daily-lock refusal (1b), trigger placement and read-back with a fake BloFin
client (1c), WebSocket reconnect and staleness (2). Targeted tests while
iterating; the full backend gate once at the merge-ready head
(`alphatrade_test_audit` with a `gwNN` worker).

## 10. Open questions for Sofien

1. D1: approve the `owner_instruction` plan authority (protocol change), or
   prefer the slower Watcher-strategy route?
2. Default risk for Telegram trades: the configured risk per trade (proposed),
   or a smaller fixed default?
3. Default TP ladder when the message has no TP: proposed the bot's ladder
   shape (TP1 1R 15%, TP2 2R 50%, TP3 3R 20%, runner 15%). With 2–3 given TPs:
   equal split, last TP takes the rest, no runner.
4. Sane distance: 8% from the current price for entries/triggers, 10% max stop
   distance. OK?
5. "Volume slows" / "no huge pump" definitions in section 6. OK?
6. The migration (new table; and D1's CHECK change) on the shared staging DB
   needs his OK before `alembic upgrade head` runs there.
7. Demo `order-algo` support is UNKNOWN; the first call on demo decides D2's
   fallback.

## 11. Owner decisions (Sofien, 6 Dec 2026, ~16:40 UTC)

Sofien approved the plan in his own message to the coordinator on 6 Dec 2026
(~16:40 UTC): "Yeah, you can go ahead with everything." / "You can add a new
database table, of course" / "implement all of this and then we can refine".
His answers to section 10, as relayed by the coordinator:

1. D1 approved: Telegram trades go through the bot's normal path (an
   `owner_instruction` plan authority through the unchanged risk claim, ladder,
   backup stop and journal); the CHECK-constraint change and migration are
   approved.
2. Risk: the configured risk per trade.
3. Take-profits: the message's TPs when given; otherwise at the next
   support/resistance levels beyond the entry, found with the bot's existing
   structure code (higher-chart swing levels, as the Nested first-level ladder
   uses), with the bot's ladder sizes (TP1 15%, then 50% + 20%, or 70%; 15%
   runner). No level found: the bot's standard ladder, and the reply says so.
4. Distance bounds 8% / 10%: fine.
5. Conditions: for a level that trades against the move into it (a short
   after a rise into resistance, a long after a fall into support) the
   exhaustion guards are the default: volume and momentum must fade into the
   level, and a candle that slices through the level means no trade (skipped,
   with the reason). `instant` / `limit` rests the raw trigger order on BloFin
   with no guards.
6. Latency: adopt every route that cuts it; the "now" path should be one
   order request (keep-alive client, pre-warmed account state, checks in
   memory/DB), target < 0.5 s to acknowledgement, with the risk engine BLOCK
   still final.

Review of PRs 643–646 (6 Dec): `claims()` now needs a side, a listed coin and
a number (or an exact `list` / `cancel <coin>` / `cancel all`); coin suffixes
normalize to the base coin and only `TELEGRAM_TRADE_COINS` are accepted; the
risk fraction is bounded in validation too.

## Deviations

- Phase 1a came to ~1,900 non-test lines, over the ~800 split threshold, so the
  plan PR (`claude/telegram-trade-instructions`) stays docs-only and the code
  is three stacked PRs: `-core` (contracts, parser, validation, Telegram texts;
  pure, no IO), `-store` (flag and settings, table and migration, store,
  inbound handler, demo-only composition gate) and `-intake` (controller hook,
  long-poll lane, projection wiring).
- R1 uses long polling instead of a webhook (section 3).
- Phase 2 (`-conditions`, stacked on `-intake`) ships ahead of phase 1b because
  1b waits on decision D1. It adds the demo public WebSocket candle feed, the
  condition evaluator and a monitor that calls back once per met instruction;
  nothing starts the feed until the executor (1b) exists to act on a met
  condition. The feed uses `websockets` (already installed through
  `uvicorn[standard]`; no lockfile change). Section 6 defaults are implemented
  as `ConditionParameters`; one more conservative rule was added: the
  triggering close must still be within 0.5R of the level (no chasing) and on
  the entry side of the stop.
- Measured on the dev container (no network): parse 17–45 µs per message,
  validation ~8 µs. Venue and Telegram latencies are not measured: no demo
  credentials or Telegram calls are used by the agent.
- Phase 1c / D2 (7 Dec 2026, owner: "We need to have them both"): plain and
  `instant` levels rest on BloFin as trigger orders behind
  `TELEGRAM_TRADE_VENUE_TRIGGERS_ENABLED` (default off); levels with conditions
  stay bot-watched. Demo `order-algo` support, which section 1 finding 7 left
  unknown, was confirmed on the practice account. The risk claim runs at arming,
  not at the trigger, because BloFin fills a resting order with no further check
  of ours. Facts and design: `docs/blofin_trigger_orders.md`.
