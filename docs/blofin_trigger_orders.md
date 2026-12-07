# BloFin trigger orders for Telegram level instructions (Option 2)

Owner decision (Sofien, 7 Dec 2026): "We need to have them both". Option 1 (levels
watched by the bot's demo price feed, entered through the governed path) stays as
it is. Option 2 adds levels that **rest on BloFin as trigger (algo) orders**, so
BloFin fills them within milliseconds of the touch even if our worker is slow,
restarting or down. BloFin **DEMO (practice) account only**; the live read-only
client never gains an order path. Flag: `TELEGRAM_TRADE_VENUE_TRIGGERS_ENABLED`
(default `false`; with it off every level is bot-watched, as before).

Plan context: `docs/plans/2026-12-06-telegram-trade-instructions.md` (route R3,
decision D2).

## 1. Venue facts (measured on the BloFin practice account, 7 Dec 2026)

Measured by the coordinator with the owner's approval on SOL-USDT at minimum size.
Every shape below is reproduced by the fake venue in
`backend/tests/test_telegram_trade_venue_triggers.py`.

| What | Request | Answer / behaviour |
| --- | --- | --- |
| Place | `POST /api/v1/trade/order-algo` `{instId, marginMode:"isolated", positionSide:"net", side, size, orderType:"trigger", triggerPrice, triggerPriceType:"last", orderPrice:"-1", clientOrderId, attachAlgoOrders:[{tpTriggerPrice, tpOrderPrice:"-1", slTriggerPrice, slOrderPrice:"-1"}]}` | `data {algoId, clientOrderId, code:"0"}`, about 350 ms |
| Refusal | trigger price equal to the last price | `code 102071` "The trigger price cannot be equal to the latest transaction price.", returned **inside `data` with `algoId` null**: nothing rests |
| Read resting | `GET /api/v1/trade/orders-algo-pending?orderType=trigger&instId=` | listed with our `clientOrderId`, `state "live"`, `attachAlgoOrders` echoed |
| Read history | `GET /api/v1/trade/orders-algo-history?orderType=trigger` | `state "canceled"` or `"effective"` (with `actualSize`) |
| Cancel | `POST /api/v1/trade/cancel-algo` `{instId, algoId, orderType:"trigger"}` | `{algoId, clientOrderId, code:"0"}`; pending then empty, history `canceled` |
| Fire | last price touches the trigger | BloFin creates a **MARKET** order about **37 ms** later |
| Fired order | `GET /api/v1/trade/orders-history` | `clientOrderId ""` (**empty**), `algoClientOrderId` = our clientOrderId, `algoId` = our algoId, `orderCategory "normal"`; its `attachAlgoOrders` carry a `tpslId` |
| Fills | `GET /api/v1/trade/fills-history` | linked **only by `orderId`** |
| Attached stop | `GET /api/v1/trade/orders-tpsl-pending` | a separate TP/SL with its own `tpslId`, `sourceOrderId` = the filled order id, `clientOrderId ""`, `size` = the full position, `reduceOnly true` |
| Attached stop id | fired order vs resting TP/SL (measured again 7 Dec) | **they differ**: the fired order's `attachAlgoOrders` carried `tpslId "639db3f7d63e41b78acf53bb9a3bdc26"`, the resting TP/SL in `/orders-tpsl-pending` had `tpslId "10004840071"`. The only link is `sourceOrderId` (plus coin, closing side, reduce-only, blank client id) |
| Cancel TP/SL | `POST /api/v1/trade/cancel-tpsl` | **not measured on demo**: its answer is ignored (an error too); only a read-back of `/orders-tpsl-pending` decides |
| Paging / `begin` | algo pending/history and order lists | **not measured on demo**: we page with `after` = the last `algoId` / `orderId` / `tpslId` (100 per page, bounded) and pass `begin`; a full last page, an overlapping cursor or a budget run-out counts as unreadable, never as absent |
| Close | reduce-only market close of the position | BloFin removed that TP/SL automatically |
| Auth | every account/trade read | signed; unsigned answers 401 |

## 2. Routing

At arming (`GovernedDemoInstructionExecutor.venue_route`), with the flag on **and
demo data mode on** (`GOVERNED_DEMO_DATA_MODE_ENABLED=true`, one entry per coin; staging
runs with it). Outside data mode the one-entry gate is account-wide, so a trigger
resting for hours would block every bot entry: every level is then bot-watched, and
turning data mode off cancels triggers already resting (like the flag off).

- a level with **no conditions to watch** rests on BloFin: no volume, candle-close
  or slice-through guard. A level that trades *against* the move into it gets the
  exhaustion guards by default (owner decision, 6 Dec), so it is bot-watched;
- a level marked **`instant`** drops the guards and rests on BloFin;
- anything with a condition stays **bot-watched** (Option 1).

The route is stored on the row (`plan.route` = `venue` | `watch`) and never
changes: a venue row is skipped by the watch resume (`ensure_watching`), and a
watched row never places a trigger. One instruction cannot have both.

## 3. Claim at arming

The risk claim runs **at arming**, through the unchanged `PaperPlanClaimService`
(kill switch, safety epoch, demo risk v2 caps, daily loss, one entry per coin).
Claiming at the fill would not be safe: once the order rests, BloFin fills it
with no further check of ours, so a BLOCK at fill time could not undo the
position. So:

- the owner plan is sized at the trigger level (today's book shape moved to the
  level; equity, margin, leverage and contract terms from a fresh governed
  snapshot) at the configured risk per trade and the stop; the plan carries the
  trigger as a hash-bound calculation input (`venue_trigger_price`,
  `blofin-trigger-last:<direction>`) and is valid until the instruction expires;
- the claim reserves its daily-loss risk and takes the coin while it rests, so
  the daily budget, one-position-per-coin and both trade caps count it;
- the entry zone and the sizing use a **30 bp allowance** past the level
  (`TRIGGER_ENTRY_ALLOWANCE_BPS`; a bot market entry uses 10 bp), because the
  market order fills after the touch in whatever market that is;
- a BLOCK refuses arming; nothing is placed;
- the governed dispatcher sends it (`GovernedBloFinDemoProvider.submit` places
  the algo order for a trigger plan). A refusal with `algoId` null (102071) is
  recorded as rejected and releases the claim at once; a lost response stays
  ambiguous and is read back by client id, never re-sent;
- **send window**: the plan lives until the instruction expires, but its one POST
  must start within 10 s of the snapshot read just before dispatch. So a lost
  response, a crash between claim and POST, a safety block or a deadline failure is
  resolved after dispatch (or claim) + 10 s + the 5 min venue-absence margin, not at
  the expiry: complete paged reads of the algo orders and their history then decide
  (present: adopted; absent: released, and the owner is told BloFin never received
  it). Until then an `absent` read proves nothing and the row is kept. The provider
  itself refuses to start the POST after dispatch authorization + 10 s (slow reads);
- **one venue id per instruction**: the trigger's clientOrderId is derived from the
  instruction (the plan's evidence id), not from the command, so a re-claim reads the
  same BloFin order;
- **late landing**: after a venue-absent release the governed loop sweeps those plans'
  algo orders every 5 minutes until the instruction expires. Found resting: cancelled
  (read back) and the owner paged. Found filled: adopted with a fresh claim on the same
  plan terms (recorded as sent, never re-POSTed), or, if that claim blocks, closed at
  once with one reduce-only order for the late fill's own size only (the coin may
  hold another trade on the same net position); the owner is paged. Handled once
  (audit event); a sweep that crashed half-way resumes the same plan and claim (ids
  derived from the released command). The sweep runs until the expiry plus the venue
  margin and one sweep interval.

## 4. What rides on the trigger

- **Bot ladder** (stepped exits on): only the stop (`slTriggerPrice`) is
  attached; the targets are bot-managed, as for every bot ladder entry (which
  enters with no attached TP/SL). When the backup stop is on
  (`GOVERNED_DEMO_LADDER_BACKUP_STOP`), the bot places its own `bs…` backup stop
  after the fill and, **once that backup stop rests**, cancels the trigger's
  attached stop, so one stop manages the trade. Until then (and always when the
  backup stop is off) the attached stop protects the fill. If it fires first the
  exit proof accepts it (the TP/SL whose `sourceOrderId` is the
  entry, no looser than the approved stop).
- **Single target** (stepped exits off): stop and take-profit are attached, as
  for a bot market entry with attached TP/SL; the exit proof links that TP/SL by
  `sourceOrderId`.

## 5. Adoption on fill

Every venue read pages (`after` = last id, 100 per page, bounded) and the histories
start 5 minutes before the plan's start (`begin`; clock skew must never hide our
order, which is picked out by its client id anyway): a busy coin with hundreds of
orders still finds the fired order. The exit proof starts at the fired market order's creation, not at
arming, so activity on the coin while the trigger rested is not read as this trade.

Slippage: the fill is compared with the plan. Beyond the stop (a gap): the governed
loop closes it with one reduce-only market order (client id `sx…`) and the owner is
told. Only after the exit proof found the trade still open and a fresh position read
shows it open (a stop that fired first sends nothing); the attempt is an audit event
stored before the order goes out, so a restart never sends it again. Past the zone but before the stop: the trade is kept and the owner
is told the actual distance to the stop in R of the planned risk.

- The governed loop reconciles the command like any bot entry:
  `reconcile_trigger_native` reads algo pending/history by our client id;
  `live` keeps it claimed (`demo_trigger_resting`); `effective` finds BloFin's
  market order by `algoClientOrderId` (its own client id is empty), reads fills
  by `orderId`, links the attached stop by `sourceOrderId` (never by tpslId), then the
  journal ("Telegram instruction"), ladder, backup stop, exit tracking and trade
  pages run unchanged. The exit proof accepts the entry row by
  `algoClientOrderId`, and an attached stop that fired by its `sourceOrderId`.
- The Telegram side (`reconcile_venue_triggers`, each runtime cycle and at
  startup) moves the row `armed` → `entered` once (compare-and-set) and tells the
  owner: "✅ Entered at 61,000.5 (BloFin trigger, filled in 37 ms)". The time is
  BloFin's own: the market order's `updateTime − createTime`.
- Everything is read from the database and the venue (algoId, client id,
  command id on the row): a restart, or a fill while the worker was down, is
  adopted on the next cycle.

## 6. Cancel, expiry, kill switch

Cancel = `cancel-algo`, then read back until history shows `canceled` (the
claim is then released) or `effective` (it fired first: adopted, and the owner is
told it was too late). An unproven cancel changes nothing and is retried.

- owner `cancel <coin>` / `cancel all` / Cancel button;
- expiry (`sweep_expired`; the governed loop also cancels once the plan's
  validity ends);
- kill switch: the Telegram runtime cancels every resting trigger on each cycle
  while it holds the lease with the kill switch on, and the governed loop (which
  reconciles despite the kill switch) cancels it too;
- daily loss lock, `TELEGRAM_TRADE_VENUE_TRIGGERS_ENABLED` off or Telegram
  trading off (`execution_refusal`), or a cancelled/expired instruction row:
  cancelled by whichever side sees it first.

Only rows with our exact client id are read as ours. The owner's own algo orders
(any other id, e.g. `attest…`) are ignored and never cancelled.

## 7. Deploy note

The trigger's BloFin clientOrderId derivation changed during review of PR #662 (from
the command to the instruction). A trigger placed by an earlier head of that branch
would not be found by this code. None exist: `TELEGRAM_TRADE_VENUE_TRIGGERS_ENABLED`
was never enabled on staging or anywhere else, and the agent placed no venue orders.

## 8. Open points

- A trigger resting for hours keeps its coin's one-entry slot (data mode only).
- The claimed dollar risk covers the 30 bp allowance; a worse fill before the stop
  is kept and reported, not resized.
- `cancel-tpsl`, algo-order paging (`after` = algoId) and `begin` are unmeasured on
  demo (answers ignored or reads treated as unreadable when incomplete).
