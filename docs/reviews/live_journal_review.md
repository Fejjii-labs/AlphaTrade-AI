# Review: BloFin live manual-trade journal (read-only)

- Branch reviewed: `claude/blofin-live-manual-journal` at `1ea5059` (3 commits, 44 files), against `main` at `b3a4316`.
- Date: 2026-12-01. Review only: no code changed, nothing deployed, no venue or staging service called.
- `file:line` references are to the reviewed branch head.

## Verdict

**NO-GO until the two blockers are closed.** Neither blocker is a read-only or secrets breach.

The safety core is sound. I found no way to send anything but an allowlisted `GET` to the live
host, no path from the trading or demo code to the live host, no secret in a log, error, alert,
API response or database row, and no real-money row counted in a demo or bot figure.

The blockers are:

1. The repository's own invariant forbids live keys, and no owner approval is recorded.
2. The backfill can stall for good on one bad window, which leaves partial real-money figures
   on screen with no warning.

## What I ran

| Check | Result |
| --- | --- |
| `tests/test_blofin_live_key_check.py`, `test_blofin_live_readonly_client.py`, `test_blofin_live_manual_mirror.py` | 115 passed |
| `tests/test_blofin_demo_manual_mirror.py`, `test_render_blueprint_settings_persist.py`, `test_model_defaults_consistency.py` | 135 passed |
| Frontend: the five touched test files (vitest) | 34 passed |
| Scratch probe: the shared mirror through the real `BloFinLiveReadOnlyClient` on `httpx.MockTransport` | Passed. Every request was a `GET` to `openapi.blofin.com` on an allowlisted path |
| Scratch probe: one unparseable history row in a backfill window | Six cycles in a row returned `live_journal_incomplete`; the backfill never advanced (blocker B2) |
| Scratch probe: venue down on the first cycle, back three days later | Windows read: days −19 to −12, −13 to −6, then −4 to +3. Days −6 to −4 were never read (S1) |
| BloFin docs, "GET API Key Info" (docs.blofin.com, fetched 2026-12-01) | Matches the module docstring (S2) |

Not run: the full backend gate, and anything on PostgreSQL. The new tests use in-memory SQLite
only, so `alphatrade_test_review` was not needed. The scratch probes were not committed.

## Blockers

### B1. Live keys contradict a written product invariant, with no recorded owner approval

- `AGENTS.md:162`: "Paper, BloFin demo, and exchange testnet only; never live keys or live order paths."
- `AGENTS.md` approval gates: credential or permission changes need Sofien's explicit OK in his own message.
- The branch adds `BLOFIN_LIVE_READONLY_*` (`backend/src/app/core/config.py:621-623`, `render.yaml`, `.env.example`) and a client for the live host. It changes neither `AGENTS.md` nor `.cursor/rules/20-trading-safety.mdc`.

What can go wrong: the canonical rules and the code disagree. The next agent that reads "never
live keys" may remove the feature, or may read the new code as proof that the rule is no longer
enforced.

Suggested fix: get the owner's explicit OK. Then record a dated, narrow exception in `AGENTS.md`
and `20-trading-safety.mdc`, in the same form as the demo-leverage exception: read-only mirror,
GET-only client, the named paths, no order path. Mode B in `20-trading-safety.mdc` already
describes read-only access, so the exception can point to it.

Related process points, also from `AGENTS.md`:

- The diff is about 2,370 lines over three concerns (client and worker, account separation, app). The rule is one concern and about 400 lines per PR.
- `blofin_live_readonly.py` matches the single-owner glob `providers/exchange/blofin*.py`, and `services/risk/mirror_economics.py` is under `services/risk/`. Both need the CODEOWNERS owner.
- All three commits carry `Full-Backend: false`. The full gate has to run once on the final head.

### B2. One bad backfill window stalls the live journal for good, with no alert and no sign in the app

- `backend/src/app/workers/blofin_live_journal.py:262-273`: backfill windows are read oldest first. A window whose report has no `next_cursor` returns `False` and is retried next interval, "in order".
- `backend/src/app/services/blofin_demo_manual_mirror.py:1794-1805`: `next_cursor` is set only when the outcome is `ok`. Outcome `incomplete` covers any skipped history row, an instrument conflict, or a dropped position row.
- `blofin_live_journal.py:163-164`: an incomplete cycle arms no backoff.
- `blofin_live_journal.py:296-304`: only a page cap is logged as an error. Nothing is paged.

What can go wrong: several "incomplete" causes repeat on every read of the same window. One
example is a one-way (`net`) position-history row with no `side`, whose opening fill is outside
the 7-day window (`_opening_side_reason`, `blofin_demo_manual_mirror.py:575-604`). The same holds
for a read error that repeats, such as a last row with no `historyId`, which raises
`MirrorReadError`. Then:

- the same window is read every 5 minutes for ever (with backoff, every 15 minutes for errors);
- no later window and no current trade is ever mirrored, across restarts too;
- rows from earlier windows stay in the journal, so the Real money stats show old trades only;
- the live cycle marker (`blofin-live-mirror-cycle`) is written but nothing reads it (the only readers, `blofin_demo_manual_mirror.py:2462-2556`, use the demo marker), so the app shows no "stale" or "failed" state.

The demo mirror does not have this problem: it has no window queue, so an incomplete read costs
only the incremental cursor.

Suggested fix:

1. Treat `incomplete` as "window done, some rows withheld": the rows that could be verified are already written, so pop the window and continue. Retry only on a raised error or a page cap, and cap those retries per window (then page Telegram and move on).
2. Read the current 7-day window first, then backfill oldest to newest or newest to oldest. Recent trades should not wait on a 90-day-old window.
3. Show the live cycle marker in the Real money views (last good read, failed, incomplete).
4. Add tests: an incomplete window, a failing window, and resume after failure.

## Should-fix

### S1. A backfill that takes more than a day leaves a gap that is never read (until the next restart)

- `blofin_live_journal.py:263-265`: the window ends are fixed from the first cycle's `now`. The last one ends at `now0 − 6 days`.
- `blofin_live_journal.py:274-287`: the normal read that follows covers `T − 7 days` to `T`, where `T` is the time the backfill finished.

What can go wrong: if `T − now0` is more than one day (venue or database outage, long backoff,
the stall in B2), trades closed between `now0 − 6 d` and `T − 7 d` are never read. The cycle
marker still says `ok`, so real-money stats are short without any sign. My probe showed a two-day
gap after a three-day outage. A worker restart heals it, because it backfills again.

Suggested fix: when the queue empties, compare the last window end with `now − 7 d` and append
windows until they overlap. Or keep the queue as "covered until" and derive windows from it each
cycle.

### S2. The key check cannot see the TRANSFER permission, and this has not been tested against a real key

- `backend/src/app/services/blofin_live_key_check.py:38-61`.

The check matches the official page. "GET API Key Info" returns `referralCode`, `uid`, `apiName`,
`apiKey`, `readOnly` (0 read and write, 1 read only), `type` (1 transaction, 2 third-party),
`expireTime`, `createTime`, `ips`, `parentUid`. There is no transfer or withdraw field. The key
page lists three permissions: READ, TRADE, TRANSFER. The check fails closed on a missing, null,
boolean, out-of-range or text `readOnly`, on a list of more than one row, and on any trade,
transfer or withdraw token.

What can go wrong: the page does not say whether a Read + Transfer key reports `readOnly` 0 or 1.
If it reports 1, the check accepts a key that can move funds between accounts. The client still
cannot use it (GET-only), so the exposure is a leaked key, not this code. The doc says so plainly
(`docs/blofin_live_manual_journal.md`, "What the key check can and cannot see").

Suggested fix:

1. Before the flag is turned on, the owner creates a Read + Transfer key on the **demo** account and notes what `readOnly` says. Record the result in the doc. This needs no code and no real money.
2. Refuse a key with an empty `ips` list (not IP-bound). This limits a leaked key and is visible in the response.
3. Refuse when `readOnly` and `read_only` are both present and differ (`blofin_live_key_check.py:48` takes the first and ignores the second).

### S3. The dashboard "Real money" view is not only the live mirror

- `backend/src/app/services/journal_performance_dashboard_service.py:127-130`: scope `REAL` is `MANUAL` rows with a real exchange recorded, plus `BLOFIN_LIVE_MANUAL`.
- `frontend/src/components/dashboard/TraderDashboardView.tsx:226-238`: the Real money section calls `scope="real"` under the text "Hand trades on your live BloFin account, mirrored read-only."
- `journal_performance_dashboard_service.py:141`: the scope label still reads "Real trades (manually logged, real exchange recorded)".

What can go wrong: a hand-logged `MANUAL` trade on any exchange counts in a view labelled as the
BloFin mirror. If the owner logged a real BloFin trade by hand and the mirror then imports it,
it counts twice, because the live mirror never reconciles hand-entered rows
(`reconciles_manual_rows=False`). The Trades and Stats tabs do not have this problem; they filter
on the source.

Suggested fix: pass `source=blofin_live_manual` from the dashboard section (the route already
takes `source`), or split a mirror-only scope. Update the label.

### S4. Rolling back, or deploying the worker before the API, breaks the owner's journal

- `backend/src/app/db/models.py:270-283` and `:2903`: `source` is a non-native enum with `validate_strings=True`. No migration is needed for the new value, which is correct.
- `backend/src/app/schemas/common.py:500`.

What can go wrong: a build without `BLOFIN_LIVE_MANUAL` raises `LookupError` when it loads a
live row. Once the worker has written one, an older API build (rollback, or API deployed after
the worker) fails every unfiltered journal query for that organization.

Suggested fix: add to the doc: deploy the API and the worker first, turn the flag on last; before
a rollback past this change, turn the flag off and delete or re-source the live rows.

### S5. No test drives the mirror through the real live client

- `backend/tests/test_blofin_live_manual_mirror.py:71-78` and `:398`: every mirror and worker test uses the demo fake `_Client`.

What can go wrong: the mirror's requests and the client's allowlist are tested apart. A later
change to either (a new parameter such as `instId`, a new endpoint) is refused only in
production. With B2 that means a silent, permanent stall. My probe shows the two agree today.

Suggested fix: one test that runs `BloFinDemoManualMirror(account=LIVE_ACCOUNT)` and one worker
cycle through `BloFinLiveReadOnlyClient` on `httpx.MockTransport`, and asserts method, host and
path for every request.

### S6. Tests that do not prove what their names say

- `backend/tests/test_blofin_live_readonly_client.py:241-248`: the loop over `("paper_internal", "paper_exchange_demo")` discards `mode` (`del mode`) and always uses `paper_internal`. Mode C is not checked.
- `backend/tests/test_blofin_live_manual_mirror.py:384-415`: "backfills in order" asserts only three `positions` reads. The fake ignores `begin` and `end`, so window bounds and order are not checked.
- `backend/tests/test_blofin_live_readonly_client.py:205-217`: the import guard searches for the text `exchange.blofin_live_readonly`. `from app.providers.exchange import blofin_live_readonly` passes it.
- `backend/tests/test_blofin_live_manual_mirror.py:334-359`: Telegram, SFP, risk and cooldown separation is asserted by "the text `BLOFIN_LIVE_MANUAL` is not in the module source". The queries are allowlists today, so the result is right, but a later `source != …` or an unfiltered query would still pass.

Suggested fix: use `mode`; record `begin`/`end` per window and assert them; match imports with
`ast`; add one behaviour test per figure (seed a closed live row with a large P&L, assert the
daily summary, SFP forward test, daily-loss and autonomous stats do not move).

### S7. Other missing tests

- Route level: `account` on `/journal/trades`, `/journal/statistics` and `/journal/comparison`, default and `real_money`. Only the repository is tested.
- PostgreSQL: the per-account advisory lock (`blofin_demo_manual_mirror.py:1599-1620`) and `exact_prefix` with the live prefixes. All new tests run on SQLite, where the lock is skipped.
- Secrets: a log-capture test that a full cycle, a refused key and a venue error log none of the key, secret, passphrase, signature, `uid` or `apiKey`. Today one test checks one exception text.
- The key-info payload carries `uid` and `apiKey`. A test should pin that it is never logged or stored.

### S8. The Real money badge is missing on the trade detail view

- The badge is rendered in `JournalTradesTable.tsx:49-52`, `TradeStats.tsx` and the dashboard section only.
- The detail view (`frontend/src/lib/api/journal-trade.ts:64`, `GET /journal/trades/{id}`) has no marker.

What can go wrong: a direct link or an agent answer opens a real-money trade with nothing that
says so.

Suggested fix: render `RealMoneyBadge` in the detail header when `source === "blofin_live_manual"`.

## Nits

- `blofin_live_readonly.py:257`: a body with no `code` is treated as success (`payload.get("code", "0")`). Refuse a missing `code`.
- `blofin_live_readonly.py:202` and `:222-223`: `before_send` is an unused hook that runs any callable inside the request loop. Remove it from the live client.
- `blofin_live_readonly.py:221`: `httpx.Client` uses the environment's proxy settings (`trust_env` default). Consider `trust_env=False` for the signed live client, if the Render worker needs no proxy.
- `blofin_live_journal.py:176-178`: a transient key-check failure returns before `_record_failed_cycle`, so an older `ok` marker stays. Harmless today because nothing reads the marker (see B2).
- `blofin_live_journal.py:188-191` and `safety_alerts.py:110`: the comment says "then every 6 h", but `_paged` stops any second page until the worker restarts. Make the code or the comment match.
- `blofin_live_key_check.py:26-35`: `LIVE_KEY_REFUSAL_REASONS` omits `key_check_rejected` and `key_check_unavailable`, which the worker also returns.
- `blofin_demo_manual_mirror.py:1720`, `:1787`, `:1942`: three log events keep the `blofin_demo_manual_mirror_` name for live runs. Use `account.log_prefix`, as the other events do.
- `blofin_live_journal.py:296-304`: a live page cap is logged only. The demo mirror pages Telegram (`blofin_demo_mirror_page_cap`).
- `journal_excursion_replay_service.py:84`: single-trade replay can still write excursions onto a live row. Only the batch path is guarded (`repositories/journal_trades.py:405`), though the comment there says replay never writes to real-money rows.
- `repositories/journal_trades.py:170-179`: separation in list and stats is an opt-out (`source != live`). It is correct today because every aggregate elsewhere is an allowlist. A test that fails when a new `JournalTradeSource` member is added without a decision would keep it that way.
- `TradesScreen.tsx:66-72`: the real-money list reads 200 rows with no paging, and cancelled rows and the cycle marker count toward the 200.
- `AccountPicker` is always shown, also when the live journal is off. The Real money view is then empty with no explanation.
- `TraderDashboardView.tsx:140`: the dashboard account choice is component state and is lost on reload. The Trades screen keeps it in the URL.
- No account-identity pin: the demo mirror checks the key's UID against a pin (`blofin_demo_manual_mirror.py:1672-1673`); the live mirror does not. A wrong live key (a sub-account, another person's) would be mirrored into the owner's journal.
- `blofin_live_journal.py:147`: `assert org is not None` is removed under `python -O`. Use an explicit check.

## Checked and found sound

**Read-only by construction**

- `refuse_unless_allowed` (`blofin_live_readonly.py:118-142`) runs first in `request`, before headers, signature or client exist. It accepts only the exact string `GET`, an exact path from a seven-entry frozenset, no body, and strictly validated history parameters (`begin`, `end`, `after`, `limit`; ASCII digits; limit 1–100; cursor characters that cannot change the URL).
- The only send call is `client.get(...)` (`:224`). The host is a module constant; the constructor takes no URL. Redirects are neither followed nor accepted (3xx raises).
- No order, transfer, withdraw, balance or account-setting path is in the allowlist. The tests cover POST/PUT/PATCH/DELETE and trade, transfer and unknown paths, with zero requests sent.
- The module imports no trading client and no `exchange_safety`. Only `workers/blofin_live_journal.py` imports it.
- `core/exchange_safety.py`, `core/blofin_readonly_access.py`, `blofin_client.py` and every order path are untouched by the diff. `BloFinClient`, `BloFinReadOnlyClient`, `assert_demo_host`, settings validation and the read-only factory still refuse `openapi.blofin.com`. The live credentials are separate settings and reach no demo or trading factory.
- The request signature (path, `GET`, timestamp, nonce; HMAC-SHA256 hex, then base64) matches BloFin's documented scheme.

**Key check**

- It is the first venue call of every cycle (`blofin_live_journal.py:140-144`). A refusal reads nothing else, logs a static reason token, pages once and arms a backoff.
- An auth error, any unexpected exception, a non-dict payload and a multi-row list all refuse. A transient failure refuses without paging.
- Gates before any I/O: flag, all three credentials, a valid pinned organization UUID, paper posture (`EXECUTION_MODE=paper`, real trading off). The owner is the single `owner` member, never guessed.

**Secrets**

- Credential fields are `repr=False`. Logs carry event names, `error_type`, the path and reason tokens only. Client error text is redacted against the three credentials. The worker never logs exception messages.
- The Telegram alert carries the reason token only. The key-info payload (`uid`, `apiKey`) is passed to the check and dropped; `parse_account_permissions` keeps field names, not values.
- Journal rows store venue history, position and order ids, as the demo mirror does. No UID, key or signature is stored. `render.yaml` declares the variables with `sync: false` on the worker only.

**Account separation**

- I listed the 46 files in `backend/src/app` that query `JournalTrade` and read the filters of every one that aggregates, lists or picks a "latest" trade. Each is an id or link lookup, a source allowlist that does not contain the live source, or covered by the new default `account_scope_clause(DEMO)`. The demo and paper lifecycle services (manual demo, governed demo, lifecycle projector, attribution) I checked by their filter columns only: they select by lifecycle, plan, position or trade id, which a live row never has.
- By area:
  - Telegram daily, weekly, monthly summaries and lessons: `PAPER_EXECUTION` only.
  - SFP forward test: `PAPER_EXECUTION` with a lifecycle id.
  - Daily risk, daily loss, cooldown, autonomous guard: source allowlists, lifecycle id required.
  - Autonomous strategy stats: `COUNTED_SOURCES` allowlist; the live source lands in `EXCLUDED_SOURCES`.
  - Demo performance card: `exchange == "BLOFIN_DEMO"` and the demo ref prefix.
  - Dashboard: rule allowlists per scope; live rows are in `REAL` only (see S3 for what else is there).
  - Trading profile, attention, daily review, dashboard summary: allowlists without the live source.
  - Agent "last trade" reads: the live source is excluded unless asked for by id or origin, and the answer then says "REAL MONEY".
- `journal_mirror_economics()` is unchanged. The risk queries that use it also require a paper or demo source and a lifecycle id, so live rows cannot enter them.
- The journal API cannot create, edit venue facts on, re-source or delete a live row. `blofin-live-` refs and `blofin-` tags are reserved for the server. `JournalTradeUpdate` has no `source` or `exchange` field.

**Mirror generalisation**

- Every new parameter defaults to `DEMO_ACCOUNT`, whose identifiers equal the old literals. `_for_account` returns demo drafts unchanged. Demo log event names are byte-identical. The UID pin and `BLOFIN_IMPORT_START_AT` still apply to the demo account. The existing demo suite passes unchanged.
- Live rows use their own source, exchange, ref prefixes, cycle marker and advisory-lock key. The demo row query (`blofin-demo-` prefix or the three demo sources) cannot select a live row, and the reverse holds too. The live mirror never matches a bot entry or claims a hand-entered row.
- Row keys and dedup: `blofin-live-history:{historyId}` and `blofin-live-open:{positionId}:{createTime}` under the existing unique index on (organization, external_ref). Rows are read after the advisory lock is taken. Re-running a window is idempotent.
- Failure handling inside one read is the demo logic unchanged: a failed or capped history read raises before any write and the worker rolls back; a capped fills, funding or orders read withholds the affected figures instead of estimating them. One window is one transaction.
- Paging: at most `BLOFIN_DEMO_MANUAL_MIRROR_MAX_PAGES` pages of 100 per endpoint and window, with the pacing and retry settings of the demo mirror; the client adds its own rate limit.

**Frontend**

- `parseJournalAccount` maps anything but `real_money` to `demo`. The demo view sends no `account` parameter, so its requests are unchanged; the server default is `demo` on all three routes.
- In the Real money view the "New demo order" button, the demo sync line and the demo fills list are hidden. The badge shows on live rows only (see S8 for the detail view).
- The generated OpenAPI files and hashes were regenerated with the schema change.
