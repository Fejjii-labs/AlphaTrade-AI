# BloFin demo hand-trade journal mirror

Read-only. This path does not place, cancel, or amend orders, and it does not
enable real-money trading. It runs inside the existing BloFin demo snapshot
worker on each cycle, including when the saved snapshot is still inside the
refresh interval. The snapshot itself is not fetched again while it is fresh.
A mirror read failure rolls back only the mirror write and does not back off
the snapshot cycle. That failure is stored, and the card stays withheld.
Positions history that finishes is kept when fills, funding, or orders hit
the page cap. Those rows stay unverified, and the headline stays withheld
unless the stored cycle marker's only cycle tag is `mirror-cycle:ok`.
That marker cannot be created, edited, annotated, retagged, or deleted
through the journal API. A missing marker withholds the headline, including
when there are no closed rows. Realized P&L stays empty until the marker's
only cycle tag is `mirror-cycle:ok`. Two slices of one position that close at the same time do not
verify funding. A funding timestamp that falls in more than one slice
leaves every claimant unverified. A history row or funding bill that does
not parse, a positions element that is not an object or does not parse, or
an instruments element that is not an object, withholds the cycle.
Two rows for one instrument with a different contract value or settlement
currency withhold the cycle as well.
A repeated `historyId` does not. An open tracker is cancelled only when
every positions row parsed, including when the positions list contains a
non-object. A closed `blofin-demo-history:` row cannot be
deleted through the journal API.

The flag name is `BLOFIN_DEMO_MANUAL_MIRROR_ENABLED`. It defaults off. This
document names the flag only. It is not set in `render.yaml` and this change
does not edit environment variables or Render.

The mirror runs only inside the snapshot cycle. That cycle, and therefore
the mirror, starts only when `BLOFIN_DEMO_SNAPSHOT_SYNC_ENABLED` is true and
the paper worker is armed. Credentials are either the complete
`BLOFIN_READONLY_*` set or, when that set is absent, `BLOFIN_API_KEY`,
`BLOFIN_API_SECRET`, and `BLOFIN_API_PASSPHRASE` in `paper_exchange_demo`,
or in `paper_internal` when `BLOFIN_DEMO_SNAPSHOT_INTERNAL_READ_ENABLED` is
true. The activity worker still requires the dedicated read-only key.
A partial read-only set skips with `readonly_credentials_required` before
any database or venue call. The snapshot flag and the armed-worker check
default closed. The client remains GET-only.

On the `paper_internal` main-key path
(`BLOFIN_DEMO_SNAPSHOT_INTERNAL_READ_ENABLED`, property
`blofin_paper_internal_main_key_selected`), the mirror runs the #304
organization pin and UID check inside `apply` before instruments,
positions, or history. A missing `BLOFIN_ACTIVITY_ORGANIZATION_ID`, an
organization that does not match the mirror owner, or an empty
`BLOFIN_ACTIVITY_EXPECTED_UID` raises before any venue call. The UID
compare's only request is `GET /api/v1/user/query-apikey`. A mismatch or
an unverified UID raises before the other reads. The check is in the
mirror, not a startup refusal of `BLOFIN_DEMO_MANUAL_MIRROR_ENABLED`,
so it still runs when the stored snapshot is fresh and snapshot sync is
skipped. A disabled mirror performs no venue read. `paper_exchange_demo`
and the dedicated read-only key do not take this extra gate. The refusal
log is `blofin_fallback_sync_refused` with a reason token, and the UID
result is `blofin_snapshot_identity` (`verified` or `mismatch`). Neither
log includes the UID or the key.

While the flag is off, the demo card does not publish a hand-trade win rate.
The activity-worker `fillPnl` figures stay withheld for the reason in
[blofin_demo_snapshot_worker.md](blofin_demo_snapshot_worker.md).

## Endpoints

All calls are GET. The client is the dedicated read-only BloFin demo client.
Unknown paths and every non-GET method are refused before a request is sent.

| Endpoint | Role |
| --- | --- |
| `GET /api/v1/account/positions-history` | One closed or partial-close slice. |
| `GET /api/v1/account/funding-fees` | Funding bills. Positions history has no funding field. |
| `GET /api/v1/trade/fills-history` | Order ids only. `fillPnl` is not used. |
| `GET /api/v1/trade/orders-history` | `slTriggerPrice` and `tpTriggerPrice` when the opening order carried them. |
| `GET /api/v1/account/positions` | Open remainder after a partial close. |
| `GET /api/v1/market/instruments` | `contractValue` and `settleCurrency`. |

Official pages, read 2026-10-18:

- Positions history: <https://docs.blofin.com/index.html#get-positions-history>
- Funding fee history: <https://docs.blofin.com/index.html#get-funding-fee-history>
- Trade history (`fillPnl`): <https://docs.blofin.com/index.html#get-trade-history>
- Order history (fee described as "Fee and rebate"): <https://docs.blofin.com/index.html#get-order-history>

## Field semantics

`realizedPnl` is documented as "Realized profit and loss". The published ETH
row (side `buy`, open 1591.8, close 1592.5, `closePositions` 1, `realizedPnl`
`0.7`, `fee` `0.190536`) equals `(close - open) * contracts` and does not
subtract `fee`. `fee` is "Trading fee". Both published examples are positive.
The positions-history page does not define a negative fee.

`fundingFee` is "A positive value means received; a negative value means
paid." The funding route requires `begin` and `end` and covers at most seven
days. The mirror looks back seven days minus one second so that call stays
inside the documented window.

Only the first read after a worker start looks back the whole seven days.
After a read that ends `mirror-cycle:ok`, the worker keeps that read's end in
memory per history endpoint. The next positions-history read starts
`BLOFIN_DEMO_MANUAL_MIRROR_OVERLAP_SECONDS` (default 600) before it, never
earlier than seven days. When that read returns rows, fills, funding, and
orders are read from the earliest returned `createTime` minus the overlap, and
positions history is read again from there so overlapping older slices still
mark shared funding. Only the returned rows are written; older slices keep the
economics from the read that first saw them. With no new rows, fills, funding,
and orders are not read. A failed, capped, or incomplete read keeps the
previous cursor. A restart reads seven days again.

A full seven-day read also runs at least every
`BLOFIN_DEMO_MANUAL_MIRROR_FULL_REREAD_SECONDS` (default 21600, six hours;
600–604800). The timer restarts only after a full read ends `ok` and commits;
a failed or incomplete full read stays due. A full read is the same read a
restart does.

Clean start: `BLOFIN_IMPORT_START_AT` (ISO 8601 with a UTC offset, e.g.
`2026-11-20T12:45:00Z`; unset by default) is a floor for every read. No
history, fills, funding, or orders read starts before it, and a position
opened before it is not written, closed or open. Native activity sync applies
the same floor: orders and fills that occurred before it are not stored, and
its cursors still advance. Use it after deleting old demo trades so a restart
or full read does not import them again.

Residual risk: a history row that the venue publishes more than the overlap
after its `createTime` is missed by the incremental reads. It reaches the
journal at the next full read, so up to about six hours plus one mirror
interval later, or sooner on a restart. A row published more than seven days
late is never mirrored, as before this change.

### Retries, page cap and memory

- **Retries.** A history page that still fails with a 429, a 5xx or a
  transport error after the client's own retries is asked again from the
  same cursor, so no row is skipped. The budget is
  `BLOFIN_DEMO_MANUAL_MIRROR_PAGE_RETRIES` (default 3, 0–10) per mirror read,
  not per page. Waits double from
  `BLOFIN_DEMO_MANUAL_MIRROR_PAGE_RETRY_BACKOFF_SECONDS` (default 5, 0–60) and
  are capped at 60 s, so the default waits at most 5 + 10 + 20 = 35 s per read.
  A stopping worker ends the wait. An exhausted budget fails the read: nothing
  is written, the cursor stays, and the next try is one mirror interval later.
  The default 300 s interval also outlasts BloFin's 5-minute IP suspension.
  Auth, request and parse errors are not retried. Each retry costs up to 3
  requests (the client retries too), so the default adds at most 12 requests
  to one read.
- **Page cap.** `BLOFIN_DEMO_MANUAL_MIRROR_MAX_PAGES` (default 40, 1–200)
  pages of 100 rows per endpoint per read. BloFin pages newest first, so a
  capped read has missed the oldest rows, and the cursor never moves past
  them. A capped positions-history read writes nothing. Capped fills, funding
  or orders keep their history rows unverified and record
  `mirror-cycle:page-cap`. Both log `blofin_demo_manual_mirror_page_cap` at
  error (endpoint, max_pages, rows, mode, since) and send the
  `blofin_demo_mirror_page_cap` Telegram safety alert (default allowlist, at
  most once per 6 h). A capped read never completes on its own. Raising the
  cap costs more requests (see the budget below) and more memory per read.
- **Not done: reading forward from the cursor.** BloFin's `before` parameter
  returns rows newer than an id, but the docs do not say which of those rows a
  page holds or in what order. Splitting the full read into time windows would
  lose the cross-window shared-funding check that the six-hour full read is
  for. So a cap is surfaced and alerted, not worked around.
- **Memory.** Each page is cut down to the fields the parsers read as it
  arrives, and the raw page is dropped. The funding and order matching needs
  all four endpoints at once, so a read still holds those compact rows until
  the journal write. Its peak is bounded by the page cap times the compact
  row size, not by how wide the venue's rows are. In the test, 30 pages of
  rows with 30 unread fields peak about 1.5 raw pages above lean rows;
  without the projection the gap is about 46 pages. The incremental read
  drops its first positions-history read before the wider re-read. A failed
  read clears its rows before the error propagates, and the worker rolls back
  and records the failure only after the exception is gone, so no traceback
  keeps pages alive. The applied log line carries at most 20 skipped rows.
  The operator backfill still reads whole rows for its replay capture.
- **Concurrency.** The snapshot cycle runs one mirror read at a time. A read
  that outlasts the interval makes the next due tick log
  `blofin_demo_manual_mirror_busy` and skip. The cursor is a single entry for
  the pinned owner.
- **Residual.** BloFin signals the end of the data with a page of fewer than
  100 rows. A venue that sent a short page before the end would end the read
  early, and the mirror cannot tell.

### Rate-limit budget

BloFin's documented limits (<https://docs.blofin.com/index.html#rate-limits>,
fetched 2026-11-04): REST calls are limited per IP to 500 per minute (a breach
suspends the IP for 5 minutes) and 1500 per 5 minutes (a breach suspends it
for 1 hour). "Trading-related APIs" are limited to 30 requests per 10 seconds
per user id. The docs do not say whether the `/api/v1/trade/fills-history`
and `/api/v1/trade/orders-history` reads count as trading-related, so this
budget assumes they do.

The client throttle is per client instance: at most
`BLOFIN_RATE_LIMIT_REQUESTS_PER_SECOND` (default 5) request attempts per
second, and up to `BLOFIN_MAX_RETRIES` (default 2) retries of a GET after a
429, a 5xx or a transport error. Each mirror run builds its own client.

A full read is the API-key check, instruments, open positions, and up to 40
(`BLOFIN_DEMO_MANUAL_MIRROR_MAX_PAGES`) pages each of positions history, fills, funding and orders: at most 163
requests. Unpaced at 5 per second, it finishes in about 33 s. That is up to
50 requests per 10 s on the same user id as the demo loop's orders, and it
would also hit the trading limit on its own.

Since this change, history pages are at least
`BLOFIN_DEMO_MANUAL_MIRROR_PAGE_PAUSE_SECONDS` apart (default 1.0, range
0–10; 0 turns pacing off), across all four endpoints. A full read therefore
takes at least about 160 s on the snapshot thread, once per six hours or once
per restart. The pause wakes up when the worker stops, and the read then fails
rather than delaying shutdown. Worst case for this worker, retries excluded
(each request can be tried up to 3 times only while BloFin is already
refusing it):

| Window | Mirror | Snapshot sync (4 per 45 s tick) | Total | Limit |
| --- | --- | --- | --- | --- |
| 10 s, per user id (trading calls) | ≤ 11 history pages | 0 (none are `/trade` calls) | ≤ 11 | 30 |
| 1 min, per IP | ≤ 61 pages + 3 setup = 64 | ≤ 2 ticks = 8 | ≤ 72 | 500 |
| 5 min, per IP | ≤ 163 for one full read; paced ceiling 301 pages + 6 setup = 307 | ≤ 7 ticks = 28 | ≤ 191; ceiling ≤ 335 | 1500 |

Even if every request were tried three times, the ceilings stay under the IP
limits (216 per minute, 1005 per 5 minutes).

An incremental read every 300 s is usually 4–8 requests. Its worst case
(203 requests: history read twice plus three dependent endpoints, all at the
page cap) is paced the same way. Not counted: the governed demo loop's
order-book reads and orders, the market-data reads, and any other service
that shares the egress IP.

`fillPnl` is "Last filled profit and loss, applicable to orders which have a
trade and aim to close position." The page does not say whether that number
is gross or net of fees or funding. The published examples are `0`. This
mirror ignores `fillPnl`. An older note in
`docs/blofin_reconciliation_presentation_repair.md` called native exit
`fillPnl` gross trading P&L. That sentence is not the current official
wording, so it does not resolve the ambiguity. The activity win rate from
PR 280 stays withheld.

`side` is documented as "Position side, buy or sell". This mirror maps `buy`
to long and `sell` to short. A `positionSide` of `long` or `short` that
disagrees is a conflict and the row is not verified. The published BCH
example is `side=sell`, open 1890, close 1887, `closePositions` 290,
`realizedPnl` `-8.7`. That figure matches a long loss,
`(1887 - 1890) * 290 * 0.01`, and does not match the short formula. The row
stays unverified. The example is not treated as proof of the side mapping.

## Formulas

`size` is `closePositions * contractValue` (base quantity).

Price P&L, same shape as paper close economics:

- long: `(closeAveragePrice - openAveragePrice) * size`
- short: `(openAveragePrice - closeAveragePrice) * size`

A closed journal row is verified only when that price P&L equals
`realizedPnl` after quantizing both to 1e-8, `settleCurrency` is `USDT`,
`fee` is present, and funding for the slice is inside the fetched window and
is not shared with a different position on the same instrument.

Journal fee: a non-negative positions-history `fee` is a cost. A negative
`fee` is stored as a rebate (a negative fees amount) so subtraction adds it
back. The negative-fee case is inferred from the order-history label
"Fee and rebate" and from the existing reconciliation note that BloFin fill
fees use a positive cost and a negative rebate. Positions history itself does
not say that.

Journal funding is `-fundingFee`, so paid is positive and received is
negative. Net, only when the row is verified:

`net = price P&L - fee - funding`

Slippage is `0` on a verified row. Unverified closed rows stay `CLOSED` with
result `OPEN` and empty gross, net, fees, and funding, and the tag
`pnl-unverified`. Verified rows carry `pnl-verified`.

R is `net / planned_risk_amount` when a protective stop is known.
A long stop must be below the entry. A short stop must be above it. One
distinct stop or target is stored. Several candidates store none.
`planned_stop_price` and `planned_risk_amount` are filled only when the stop
is still empty, so a later tag does not overwrite a plan someone already set.

## Journal identity

Source for a new row is `blofin_demo_manual`. Exchange is `BLOFIN_DEMO`.
Timeframe is `manual`.

Closed slice key: `blofin-demo-history:{historyId}`.
Open remainder key: `blofin-demo-open:{positionId}:{createTime}`.

The organization already has a unique index on `(organization_id, external_ref)`.
A rerun updates the same row. Economics are recomputed when the stored
`blofin-history:` tags are empty or a subset of the ids just fetched. If the
seven-day window has dropped an older slice, the stored economics are left
as they are.

A partial close is one closed row per `historyId`, plus an open tracker for
the remainder still returned by `GET /api/v1/account/positions`. When that
position disappears, the open tracker is cancelled with `flat_on_venue`.
Its result stays `OPEN` and its net stays empty, so it is not a second trade
and it is not a win or a loss.

An open AlphaTrade row with source `manual_demo_test` or `manual`, exchange
empty or `BLOFIN_DEMO`, no `external_ref`, the same user as the pinned
mirror, and the same normalized symbol, direction, entry, and size is
updated in place. Another member's matching row is left open. Source stays
`manual_demo_test` or `manual`, so the row is not a second copy and it is
not included in the hand-trade win rate. More than one match is logged and
skipped, and that cycle is not `mirror-cycle:ok`, so the headline stays
withheld. The stuck open example
`912f2bfd-9061-4196-82bd-a17a0650c14e` is this shape when the venue slice
matches. This repository change does not call BloFin, so it does not prove
that the live row matches a venue close.

That close writes the venue net onto the journal row, sets
`external_ref` to `blofin-demo-history:{historyId}`, and adds the server tag
`blofin-reconciled`. Risk, the daily lock, open exposure, and the paper loss
cooldown treat a row as mirror economics only when its source is
`blofin_demo_manual` or its `external_ref` has the exact server prefix
`blofin-demo-history:`. Tags are not read. A case or whitespace variant of
the prefix does not qualify. A stuck governed demo-test row, including
`912f2bfd-9061-4196-82bd-a17a0650c14e` when the venue slice matches, keeps
source `manual_demo_test` and receives that history ref, so the close does
not count toward the daily lock. Generic create, update, venue correction,
and import reject a client `external_ref` that is a case or whitespace
variant of `blofin-demo-`, and they reject a client tag that contains a
double quote or starts with `blofin-` after trimming. `external_ref` is a
venue fact, so a lifecycle row cannot change it through the generic update.
Promotion reads paper-validation trades, and the mirror does not write
those. A lifecycle-backed row keeps the entry time, so the day's trade count
still includes the close. A closed row contributes zero open exposure,
including a reconciled `manual_demo_test` row. An open manual demo fill still
counts toward the day's trade count and open exposure.

## Tags after the mirror

`POST /journal/trades` rejects source `blofin_demo_manual`. Create, update,
venue correction, and import reject a tag that contains `"` or starts with
`blofin-` on every row. The generic trade update also rejects venue prices,
size, fees, funding, result, net, the external ref, and `pnl-verified` /
`pnl-unverified` tags on a mirrored row.
`PATCH /journal/trades/{id}/annotation` accepts `strategy_label`,
`user_strategy_id`, `grade`, and `notes`. It does not accept prices, size,
fees, or P&L. An empty string clears strategy, grade, or notes. Grade is
`A` through `D` with an optional `+` or `-`, or `F`, stored as one `grade:`
tag so the journal table does not need a new column. That grade is a hand
annotation. It is removed before a row is treated as verified, and it is not
selected into journal statistics, discipline scoring, or confidence
calibration. There is no Alembic revision. The source value fits the existing
portable VARCHAR enum.

The journal entry shows the form when the source is `blofin_demo_manual` or
the external ref starts with `blofin-demo-`. The annotation route accepts
the same reconciled rows: source `blofin_demo_manual`, or source
`manual_demo_test` or `manual` whose external ref starts with
`blofin-demo-`. Other sources are rejected. Strategy analytics groups a
`blofin_demo_manual` row by its
strategy id, or by the trimmed strategy label when no id is set.

## What the card shows

Win rate, realized P&L, average R, and count come from the signed-in user's
closed `blofin_demo_manual` rows. Another member's rows and cycle marker
are not part of that headline. The snapshot freshness check used by the
worker reads the pinned user's saved snapshot. The BloFin connection
itself stays an organization credential.

- Flag off: `manual_mirror_status=disabled`. Headline numbers stay empty.
  The reason still names the unresolved `fillPnl` basis.
- Flag on, and any closed mirrored row is unverified: status `withheld`.
  Win rate, realized P&L, count, wins, and losses are empty.
- Flag on, and the latest mirror read failed or stopped at the page cap:
  status `withheld`, even when older closed rows are still in the journal.
- Flag on, and every closed mirrored row is verified, and the cycle
  marker's only cycle tag is `mirror-cycle:ok` (including a successful read
  with no closed rows): status `ready`. A missing marker, or any other cycle
  tag, withholds the headline and leaves realized P&L empty. A row counts
  only when its external ref is
  `blofin-demo-history:{id}`, it carries `pnl-verified`, and its stored net
  equals price P&L minus fee minus funding. The card does not also print an
  activity sentence that
  says win rate and realized P&L are withheld, and it does not attach the
  mirror exit window to that sentence. Win rate is wins / (wins + losses).
  A net of zero is a scratch: it counts as a trade and it is not a win or a
  loss. Average R is
  the mean of `net / planned_risk` where risk is positive, quantized to
  0.0001. The method id is `positions-history-price-pnl-fee-funding/v1`.

The activity `fillPnl` method id stays
`closed-round-trip-fillpnl-fee-recorded/v1` and is still not published.

## Liquidations

A position is labelled in the journal from what BloFin reports. Two different labels, kept apart:

- **Liquidated**: BloFin says so. `exit_reason` is `liquidation` and the row gets the tag `liquidation`.
- **Lost full margin**: not liquidated, but the final closing slice's `realizedPnlRatio` (realized P&L
  as a share of the position's margin) is at or below -1. `exit_reason` is `full_margin_loss` and the
  row gets the tag `full-margin-loss`. A ratio below -1 means margin had been added and the trade was
  then closed by a normal order.

What BloFin reports (read-only measurements on the live account; the demo mirror shares this code):

- Orders-history carries `orderCategory` with the values `normal`, `sl`, `tp` and `full_liquidation`.
  `partial_liquidation` and `adl` may also exist per BloFin's API but were not seen. Orders also carry
  `cancelSource`, including `cancel_by_liquidation`.
- Since 1 Sep 2026 there are 13 `full_liquidation` orders. They match 13 of the 21 trades that the
  earlier ratio-only rule labelled "liquidation".
- The other 8 of those 21 were closed by normal market or limit orders. They include the four large
  10 Nov 2026 losses (BEAT, HBAR, NATGAS, RAVE), which lost more than their whole margin (margin had
  been added) and were then closed by a normal market order. They are "Lost full margin", not liquidated.
- Positions-history `liquidationPositions` was 0 on every row, so it is not a reliable flag on its own.

Rules. A position is **liquidated** when any order linked to it has `orderCategory`
`full_liquidation` or `partial_liquidation`, or when `liquidationPositions` is above 0 on any of its
closing slices. Orders are linked through the mirror's existing order-id linking (`order_ids` on the
journal row, from the orders-history read). `adl` (auto-deleveraging) is **not** treated as a
liquidation. A position is **Lost full margin** when it is not liquidated and the ratio rule above
holds on its **final** closing slice (an earlier partial close with a deep ratio does not count).

Limit: if a position's closing orders were not read in the read window (orders-history is read only
inside the window), it cannot be called liquidated. Its ratio rule then gives "Lost full margin",
which is accepted. Rows BloFin no longer returns in positions-history cannot be re-labelled.

Display. Trades → Stats and the Dashboard KPIs, for whichever account is selected, show
**Liquidations** (count and net P&L), **Lost full margin** (count and net P&L) and
**Net P&L excl. both**, each only when its count is above 0. Win rate, profit factor and every other
figure still include these trades. The Trades list shows a "Liquidated" badge and a separate
"Lost full margin" badge.

The labels are recomputed from BloFin's fields on every read and rewritten on existing rows, so a row
that stops matching loses its label. In particular a row the earlier ratio-only rule called
"liquidation" is relabelled `full_margin_loss` when no liquidation order is linked to it.

## Open questions

- The BCH `sell` example disagrees with sell = short. Rows that fail the
  price check stay unverified and withhold the headline.
- Funding is not on positions history. Coverage stops at seven days. A slice
  that opened before the window is unverified even when the price matches,
  including the published ETH row if it is fetched with a current window.
- `fillPnl` gross versus net is still undocumented.
- A negative positions-history fee is treated as a rebate by inference, not
  by an explicit sentence on that page.
- Reconciliation matches one slice's size. It does not add several partial
  closes into one existing manual row.
- Stops come from orders-history trigger prices, not from a separate TPSL
  history route.
- Contract value and USDT settlement are required. Anything else is unverified.
- The mirror runs on a snapshot-worker cycle only when
  `BLOFIN_DEMO_SNAPSHOT_SYNC_ENABLED` is on, the worker is armed, and either
  the `BLOFIN_READONLY_*` set or the absent-set demo-key fallback is ready,
  and only when `BLOFIN_DEMO_MANUAL_MIRROR_ENABLED` is also on. A fresh
  snapshot still mirrors. A failed mirror does not delay the next snapshot.
