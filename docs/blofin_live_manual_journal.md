# BloFin live manual-trade journal (read-only)

AlphaTrade mirrors the hand trades you make on your **live** BloFin account into the
journal, so real-money trading gets the same journal, stats and reviews as the demo.

**This is read-only.** Nothing here places, amends or cancels an order, transfers funds
or changes an account setting. The bot still trades only on the BloFin demo account.
Real-money trading by the bot stays impossible: `EXECUTION_MODE=paper` and
`ENABLE_REAL_TRADING=false` are required, and the trading, order and demo paths still
refuse the live host (`core/exchange_safety.py` is unchanged).

The feature is off by default and reads nothing while its keys or flag are unset.

## What it reads

One dedicated client (`providers/exchange/blofin_live_readonly.py`) talks to
`https://openapi.blofin.com`. It is GET-only and accepts only these paths:

| Endpoint | Used for |
| --- | --- |
| `GET /api/v1/user/query-apikey` | Key permission check, first read of every cycle. |
| `GET /api/v1/account/positions-history` | Closed (or partly closed) positions: size, P&L, fee. |
| `GET /api/v1/account/funding-fees` | Funding bills (positions history has no funding field). |
| `GET /api/v1/trade/fills-history` | Order ids only. `fillPnl` is not used. |
| `GET /api/v1/trade/orders-history` | Stop and take-profit prices, when the order carried them. |
| `GET /api/v1/account/positions` | The open remainder of a partly closed position. |
| `GET /api/v1/market/instruments` | Contract value and settle currency. |

Balances, pending orders and everything else are not read.

The mirror is the demo manual mirror ([blofin_demo_manual_mirror.md](blofin_demo_manual_mirror.md)),
parametrised by account (`MirrorAccount` in `services/blofin_demo_manual_mirror.py`). The same
formulas, verify and withhold rules apply: BloFin's own size, P&L, fee and funding are stored;
a row whose price P&L, fee or funding cannot be verified stays `pnl-unverified` with empty P&L.
The demo tuning settings (`BLOFIN_DEMO_MANUAL_MIRROR_*`: page cap, retries, pacing, overlap,
full re-read) apply to the live mirror too. The live mirror does not use `BLOFIN_IMPORT_START_AT`.

Journal rows:

| | Demo mirror | Live mirror |
| --- | --- | --- |
| Source | `blofin_demo_manual` | `blofin_live_manual` |
| Exchange | `BLOFIN_DEMO` | `BLOFIN_LIVE` |
| Closed row key | `blofin-demo-history:{historyId}` | `blofin-live-history:{historyId}` |
| Open remainder key | `blofin-demo-open:{positionId}:{createTime}` | `blofin-live-open:{positionId}:{createTime}` |
| Cycle marker | `blofin-demo-mirror-cycle` | `blofin-live-mirror-cycle` |

Live rows cannot be created, edited, annotated beyond strategy/grade/notes, or deleted through
the journal API. The live mirror never matches or reconciles a bot or a hand-entered demo row.

### Backfill

Each cycle reads the current 7-day window first, so recent trades never wait on old history.
After a worker start, the same cycle then queues windows back `BLOFIN_LIVE_JOURNAL_BACKFILL_DAYS`
(default 90, 7-365) in 6-day steps, newest first, each a normal 7-day mirror read (the funding
route covers at most seven days). A window that finishes with some rows withheld counts as done:
its verified rows are already written. A window that raises an error or hits the page cap is retried
on the next cycles, up to 3 times, then skipped with one Telegram page (`blofin_live_window_skipped`).
Backfill windows never write the cycle marker; only the current read does. If the worker is idle for
longer than the current window (an outage), the windows between the last good read and the current
window are queued the same way, so no period is left unread.

The backfill re-reads existing rows and rewrites them from BloFin's fields, so a worker restart also
puts the liquidation label (below) on rows mirrored before it existed, as far back as the backfill
window (default 90 days).

The Real money views show the marker: last read finished / some trades withheld / failed / page limit.

## Liquidations

A closed position is marked **liquidated** in the journal: `exit_reason` is `liquidation` and the row
gets the tag `liquidation`. Trades → Stats and the Dashboard KPIs then show a **Liquidations** count
and **Net P&L excluding liquidations** next to the normal Net P&L, only when the count is above 0.
Win rate, profit factor and every other figure still include the liquidations. The Trades list shows
a "Liquidated" badge on those rows.

How it is detected, and why. BloFin does not flag liquidations reliably in positions-history. On the
live account (rows from 9-12 Nov 2026, read-only), `liquidationPositions` was "0" on all 19 rows,
including four rows the owner confirmed were liquidations (BEAT, HBAR, NATGAS and RAVE on 10 Nov,
about -$8,600 together). `realizedPnlRatio` (realized P&L as a share of the position's margin) was
-6.59, -2.34, -3.03 and -1.36 on those four; no other row was at or below -1 (the rest ranged from
-0.24 to +0.73). In isolated margin a loss of 100% or more of the margin is only possible through
liquidation (a ratio below -1 means margin had been added). So a position is liquidated when:

- `liquidationPositions` is above 0 on any of its closing slices, or
- `realizedPnlRatio` is at or below -1 on its **final** closing slice. A liquidation closes whatever
  is left, so it is always the last slice; an earlier partial close with a deep ratio is a manual
  close and does not mark the position.

The label is recomputed from BloFin's fields on every read and rewritten on existing rows, so a row
that stops matching loses it. Limits: the ratio rule is an inference from one measured account in
isolated margin, not a BloFin-documented liquidation flag. A position closed by hand after losing
more than its margin (only possible with added margin) would also be labelled. Rows BloFin no longer
returns in positions-history cannot be re-labelled.

## Safety guards

1. **Separate client, pinned host.** The host is a constant; the constructor takes no URL. The
   client does not import or subclass the trading clients and `core/exchange_safety.py`.
2. **Allowlist before I/O.** Any non-GET method, any path outside the table, any body, and any
   unexpected or out-of-range parameter is refused before a request is built or signed.
   Redirects are never followed.
3. **Runtime read-only key check, every cycle, before any other read.** The key must report
   `readOnly = 1`, no trade, transfer or withdraw permission, and a non-empty `ips` list (the key
   is IP-bound). Conflicting `readOnly` / `read_only` values are refused. Anything else, a missing or
   malformed response, or an unclear one is refused: nothing else is read, the reason token is
   logged (`blofin_live_key_refused`), Telegram is paged once per reason
   (`blofin_live_key_refused`), and the live cycle marker is set to `failed`.
4. **Paper posture required.** The cycle refuses unless `EXECUTION_MODE=paper` and
   `ENABLE_REAL_TRADING=false` (`paper_execution_required`).
5. **Pinned owner.** `BLOFIN_LIVE_JOURNAL_ORGANIZATION_ID` names the organization. The journal
   owner is that organization's single `owner` member; zero or several refuse
   (`live_owner_unresolved`).
6. **No secrets in logs.** Keys, secrets, passphrases, the account UID and connection strings are
   never logged; client errors are redacted. Only boolean "configured" values are exposed.
7. **Accounts stay apart.** Real-money rows never enter bot/demo stats, Autonomous strategy
   stats, bot Telegram summaries, the SFP forward test, risk, daily-loss, trade-cap or cooldown
   figures. The journal list, statistics and comparison endpoints take `account`
   (`demo` default, `real_money`); the app shows an account choice and a "Real money" badge.

### What the key check can and cannot see

BloFin's "Get API Key Info" page (docs.blofin.com, read 2026-12-01) returns `readOnly`
(`0` read and write, `1` read only), `type`, `ips`, `uid` and a few other fields. It has **no
separate transfer or withdraw field**. A key created with the TRANSFER permission is therefore not
distinguishable from the response alone. Create the key with **Read permission only** (below);
the runtime check then refuses a trade-capable key, and a transfer-capable key is prevented by how
the key is created, not detected at runtime.

## Create a read-only BloFin key

1. In BloFin: Profile → API Management → Create API Key (live account, not demo).
2. Permissions: tick **Read** only. Leave **Trade** and **Transfer** unticked.
3. IP binding. BloFin accepts single IPs only (up to 20, separated by spaces). Render's worker
   egress is shared `/24` ranges (Render dashboard → the paper worker → Connect → Outbound), which
   BloFin cannot bind. Two choices:
   - **Bound (default).** Send the live reads through a static-IP proxy and bind its IPs. A key
     with no IP bound is refused at runtime unless the opt-in below is set. (Proxy support is
     not built yet.)
   - **Unbound (owner decision, 2026-12-01).** Leave the IP box empty and set
     `BLOFIN_LIVE_ALLOW_UNBOUND_KEY=true`. The key is accepted when every other rule holds, and
     each check logs `blofin_live_key_unbound`. BloFin expires an unbound key after **90 days**:
     the journal then stops with a `key_check_rejected` page. Create a new key, update the three
     `BLOFIN_LIVE_READONLY_*` values, and set a reminder about 80 days ahead. A leaked unbound
     Read-only key exposes balances and history from any address, but cannot trade or withdraw.
     Leave **Transfer unticked**: the key-info response cannot show it.
4. Save the API key, secret and passphrase somewhere safe. The secret is shown once.
5. Do not reuse your demo key or the `BLOFIN_READONLY_*` key.

### Check the Transfer case once, on the demo account

The key-info page does not say whether a Read + Transfer key reports `readOnly` 0 or 1. Before
the flag is turned on, create a Read + Transfer key on the **demo** account, call key info once
(no real money involved) and note the value here. If it reports `1`, the runtime check cannot
tell a Transfer key from a Read key, and creating the key with Read only is the only guard.

Result: _not yet recorded_.

## Render environment (names only)

Set on the paper worker (declared with `sync: false` in `render.yaml`; values are never in the repo):

- `BLOFIN_LIVE_READONLY_API_KEY`
- `BLOFIN_LIVE_READONLY_API_SECRET`
- `BLOFIN_LIVE_READONLY_API_PASSPHRASE`
- `BLOFIN_LIVE_JOURNAL_ORGANIZATION_ID` (your organization id)
- `BLOFIN_LIVE_ALLOW_UNBOUND_KEY` (`true` only for a key with no IP bound; default off)
- `BLOFIN_LIVE_JOURNAL_ENABLED` (`true` to turn it on)

Optional: `BLOFIN_LIVE_JOURNAL_INTERVAL_SECONDS` (default 300) and
`BLOFIN_LIVE_JOURNAL_BACKFILL_DAYS` (default 90).

## Turn it on and off

On: set the three key variables and the organization id, then `BLOFIN_LIVE_JOURNAL_ENABLED=true`,
and restart the worker. Watch for `blofin_live_manual_mirror_applied` in the worker log. A refused
key logs `blofin_live_key_refused` with a reason and pages Telegram.

Off: set `BLOFIN_LIVE_JOURNAL_ENABLED=false` (or unset it) and restart. No venue call is made
while the flag is off or any credential is empty. Existing journal rows stay; delete the API key
on BloFin to revoke access completely.

## Deploy and rollback order

Deploy the API and the worker first and turn `BLOFIN_LIVE_JOURNAL_ENABLED` on last. The new
`blofin_live_manual` source value needs no migration, but a build without it fails to load a live
row, so an older API build (a rollback, or an API deployed after the worker) breaks every unfiltered
journal query for that organization once a live row exists. Before rolling back past this change,
turn the flag off and delete or re-source the live rows.

## Known limits

- The funding route covers seven days. A position held across more than about six days stays
  unverified (empty P&L) rather than guessed.
- A transfer-permission key is not detectable at runtime (see above).
- A history row BloFin publishes long after it closes reaches the journal at the next full read.
- Reconciliation formulas follow the demo mirror and were checked on demo data and fixtures
  shaped like BloFin's documented responses, not on a live account.
