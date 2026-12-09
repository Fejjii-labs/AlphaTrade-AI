# Nested limit entries on the BloFin demo

Owner approval (Sofien, 9 Dec 2026): let the governed BloFin **DEMO** bot enter Nested
Continuation trades with a **resting limit order** instead of a market order, behind a
switch that is **off by default**. Practice account only: the live read-only client gains
no order path, and every `core/exchange_safety.py` refusal is unchanged.

Flag: `GOVERNED_DEMO_NESTED_LIMIT_ENTRY` (default `false`). It acts only together with demo
data mode (`GOVERNED_DEMO_DATA_MODE_ENABLED=true`, which needs `RISK_MODEL_V2_ENABLED=true`):
outside data mode the one-entry gate is account-wide, so an order resting for hours would
block every other coin. With the flag off, or data mode off, Nested enters at market as
before. D-line, SFP and Telegram trades are never limit entries.

Why: the 8 Dec research loop (`docs/strategies/research_loop_2026-12-08.md`, item h; lab
candidate `research/lab/candidates/nested-limit-signal-close.json`) found a limit at the
signal price gains about +0.027R per Nested trade (maker fee 0.02% instead of 0.06%, no
entry slippage); 642 of 647 signals filled. The live fill rate on BloFin is what this
measures.

## 1. The order (lab definition)

- **Price:** the signal price, the close of the confirmation candle (the detector's own
  `entry`), rounded to the BloFin tick away from a worse fill: down for a buy, up for a
  sell. The plan's stop, stepped targets and size are built from that price, as the lab
  rebuilds its ladder at the limit.
- **Rest:** until the signal's own expiry, the impulse candle's close plus the
  confirmation window (`expires_at`; 24 trigger candles), then the bot cancels it.
  Unfilled means no trade.
- **Type:** a plain `limit` on `POST /api/v1/trade/order`, **not post-only**. The lab fills a
  limit that the market already trades through at the open (`signal_limit_fill`); post-only
  would refuse exactly those orders. Such a fill pays the taker fee, and the journal records
  BloFin's real fee, so the comparison with the lab stays honest.
- **Protection on the order:** the plan's stop rides on the limit order (`slTriggerPrice`,
  `slOrderPrice -1`), so a fill is protected even while the worker is down. With a single
  target the target rides too, exactly like a market entry. With stepped exits the targets
  stay bot-managed (as for every ladder entry); once the bot's backup stop rests, the
  attached stop is cancelled so one stop manages the trade (the same rule as a fired
  Telegram trigger, `docs/blofin_trigger_orders.md` section 4).
- The plan carries the limit as two hash-bound calculation inputs (`venue_limit_price`,
  `venue_limit_rest_until`). The plan's own `valid_until` stays the short send window: the
  one POST must start within it, exactly like a market entry, so the existing lost-response
  and venue-absence rules apply unchanged.

Before the POST the provider refuses a book already at the stop, a rest window that has
ended, a cross-venue basis beyond 20 bp, and (risk v2) a size, fee or margin check that
fails at the limit price.

## 2. While it rests

The order stays claimed and counts everywhere an open entry counts:

- **One entry per coin:** the command has no lifecycle resolution, so
  `has_demo_entry_history` / `unresolved_demo_entries` block the coin; BloFin also lists
  the order as pending, so the pre-trade flatness check refuses the coin too.
- **Risk reservations, daily and equity limits:** the claim reserved its notional, its
  daily-loss risk and its trade slot; they stay reserved until BloFin shows the order
  cancelled (the unused remainder is then released).
- **Kill switch and holds:** each reconcile cycle cancels it under any hold: the kill switch
  (an equity-stop trip arms it), the daily loss lock, a paused bot, or a hold state that
  cannot be read. Turning the flag or data mode off also cancels it.

The reason is stored (audit event) before the cancel goes out. A cancel's answer proves
nothing: the next reconcile reads the order back by our client id.

## 3. Outcomes

| BloFin shows | What happens |
| --- | --- |
| `live` | keeps resting; cancelled at the expiry or under a hold |
| `filled` | adopted like any entry: journal, protection check, ladder, backup stop, exit proof, trade pages |
| `partially_filled` | **fail closed:** the filled part is kept and the rest is cancelled at once, so the stop and targets are sized on a position that no longer grows; then it reads `canceled` with fills and is managed on the filled size |
| `canceled`, nothing filled | no trade: the reservation is released and the coin is free |

A fill that lands after the expiry (the worker was down at the expiry) is kept, protected by
its attached stop, and recorded as `after_expiry`; the lab would have counted no trade.

## 4. Restart safety

Nothing lives in memory: the plan (price, rest end), the client id on the submit effect and
BloFin's own order history decide. After a restart the next reconcile reads the order by
client id (`order-detail`) and finds it resting, filled, partly filled or cancelled. It is
never re-sent. A lost POST answer is read back the same way; if BloFin has no trace once
the send window plus the 5 minute margin has passed, the existing venue-absence release
applies.

## 5. Record and messages

Audit events with `resource_type = "demo_limit_entry"` and the command id, at most one per
step: `limit_entry_placed`, `limit_entry_cancel_requested` (with the reason),
`limit_entry_filled` (first fill: average price, contracts, BloFin fee and currency,
partial, after expiry) and `limit_entry_unfilled` (the reason: `expired`, a hold, or
`cancelled_on_venue`). With the plan's calculation inputs and the journal's fees they give
the fill rate and fees to compare with the lab.

Telegram (the trade-update switch, `demo_trade_update`; sent once, after commit, no ids):

- `Limit entry placed: BTC long at 61000.5. It rests on BloFin until 09 Dec 14:00 UTC.`
- `Limit entry filled: BTC long at 61000.5, filled at 61000.5.` (then the usual trade page)
- `Limit entry expired unfilled: BTC long at 61000.5. No trade.`
- `Limit entry cancelled unfilled: BTC long at 61000.5 (the kill switch is on). No trade.`

## 6. Not measured on the demo (open points)

- How BloFin links a limit order's attached TP/SL is assumed from the trigger measurement
  (7 Dec): `sourceOrderId` = the order. If BloFin does not set it, the protection check
  reads the fill as unprotected; a single-target trade then arms the kill switch (fail
  closed) and a ladder trade is protected by the bot's backup stop.
- An attached stop with no target (`slTriggerPrice` only) on `/trade/order`.
- A taker fill of a limit that crossed at placement is possible and recorded as such.
- No guest-demo sample: this changes no screen, and the Telegram lines are the same kind
  as the existing trade-update lines.
