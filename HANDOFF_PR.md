## Handoff

### PR #713, branch `claude/fresh-start-guard-followups`: #710 review follow-ups (state 2026-12-15)

Off main `ee6a110d`. Pushed up to `014cd317` (PR #713; Griller round 1: GO WITH CONDITIONS, conditional on full-gate run 49517262776). The D1 round below is local commits on top, **not pushed**; it needs a Griller re-review on its new head. Nothing ran against a real database or BloFin: tests use fake readers or `httpx.MockTransport` on a disposable Postgres.

| Item | Commit | What changed |
|---|---|---|
| red tests C2-C5 | `99d27b79` | Failing tests first. |
| C2 venue check (Griller C3, finding 2) | `e6cf1f0f` | Before any lock, `--execute` reads BloFin demo (positions, `orders-pending`, `orders-algo-pending`, `orders-tpsl-pending`) with the app's GET-only `BloFinReadOnlyClient` (dedicated `BLOFIN_READONLY_API_*` key). Anything resting refuses unless `--allow-resting-venue-orders`. No credentials, a non-demo host, an error or a 60 s timeout **fails closed**. |
| C3 liveness (Griller C4, finding 3) | `83ac855c` | Per-signal windows from each writer's slowest allowed interval (`LIVENESS_WINDOWS`): supervised loop 32 400 s, Binance 600 s, legacy scan 90 000 s, pinned to the `Settings` bounds by a test. Session check counts **any role**. |
| C4 paper loss (finding 1) | `54214a4a` | A losing closed/liquidated `positions` row or closed `journal_trades` row in the ±1 day window refuses too. |
| C5 receipts (finding 5) | `963ec321`, `07684e1b` | A committed run under any override inserts one `audit_logs` row (`FRESH_START_PURGE_OVERRIDE`) in the same transaction. `07684e1b` fixes a syntax error in `963ec321`. |
| docs, API hashes | `c79acfcf`, `014cd317` | |
| **D1** red tests (local) | `4ab4d07a` | Failing tests for the owner decision D1 and Griller's low items. |
| **D1** read-only client (local) | `361f93e7` | `orders-algo-pending` requires `orderType` `trigger` or `trailing_stop` (the two kinds BloFin lists there; TP/SL has its own path); `orderType` refused on the other pending paths; `after` cursor allowed (validated); `before` and anything else refused. |
| **D1** purge (local) | `3689b3b7` | `--skip-venue-check` is honoured **only when the BloFin demo read was attempted in the same run and failed**. A venue that answered (clear or not), or no read at all, refuses. It also needs `--manual-venue-check CHECKED-BLOFIN-DEMO-BY-HAND` and `--skip-venue-reason "..."`; the receipt's `venue_skip` holds the reason, the failed read's error (exception type only) and its UTC time. `--operator <name>` is required with `--execute`; the receipt holds `operator` and `os_user`, and the actor is `fresh_start_purge:<operator> (os:<os user>)`. Algo orders are read for both kinds. Pending lists page with `after` (100 per page) up to `VENUE_MAX_PAGES` = 10; more fails closed. `/account/positions` has no cursor, so 100+ rows still fail closed. |

Griller's conditions K3 (key/account binding), K4 (re-check BloFin by hand right before `--execute`) and K5 (verify processes stopped) are operational and unchanged. The "receipted failed attempt within 15 minutes" alternative in D1 is not implemented: the skip needs a failed read in the same run (refused runs write nothing).

Checks: see `/workspace/at-notes/wk1/fsd1.report.md`.

Open: a just-stopped worker blocks for up to 9 h unless overridden (there is no "stopped" row); the venue check covers the one demo account of the configured read-only key; the paper loss check does not net winners (conservative); `trailing_stop` reads and the `after` paging are written to the BloFin docs, not measured on demo.

### PR #710, branch `claude/fresh-start-safety`: fresh-start purge safety + Telegram memory

Based on `f216a6f1` (main `993198de` + draft PR #709). Approved by Sofien on 2026-12-14. No staging access, no purge run against any real database. Telegram, BloFin and the model are fakes in every test.

#### 2026-12-15 round: merge of main + Sofien's three decisions (local commits, **not pushed**)

| Step | Commit | What changed |
|---|---|---|
| Merge `origin/main` `3a874cd5` (#709) | `df20d2b7` | Merge commit (task-authorized, no rebase). Conflicts: `HANDOFF_PR.md` and `test_guest_demo.py` (took main's new voice WebSocket test). **Semantic conflict:** #709 re-added `telegram_conversation_state` to `PURGE_TABLES` while this branch has it in `SANITIZE_TABLES`. Kept SANITIZE only, because a table must have exactly one disposition. `ci.yml` and the guest gate merged cleanly (already in via `47a15469`). |
| a. Chat memory cleared on deploy | `ffd2d8d2` | `c10tgmemory001` upgrade now runs `DELETE FROM telegram_conversation_state` after adding `version`/`user_id` (`# destructive-ok`). `c9tgreplay001` backfills the ledger from `recent_update_ids` first, so the backfill still runs before the wipe. Downgrade also clears rows before dropping the columns, so memory saved under owner rules never reaches code that doesn't check owners. Rows saved at head have an empty legacy window, so nothing is lost for replay. Tests in `test_telegram_replay_migration.py` (3 red first). Docs: `docs/telegram_conversation.md`, `AGENTS.md`, model comment. |
| b. Open-trade chat threads purged | `fee5530c` | No code change: the existing classification already purges them. New tests in `test_fresh_start_purge_postgres.py`: the `telegram_paper_*` tables and `positions`/`journal_trades` are PURGE, and SANITIZE is only `telegram_conversation_state`. On Postgres, an open journal trade, its thread, its message and a memory turn citing it are all gone after `--allow-open-positions`, and an independent turn survives. These passed on the first run because the behaviour already existed; a mutant that moves threads to KEEP fails both tests. Docs: `AGENTS.md`, script docstring. |
| c. PR237 rollback quota-block path | `dcb46a62` | `organization_is_guest`: when `Organization` has no `is_guest_sandbox` attribute (the reviewed base), the flag is read from the table, so a guest stays a guest. Only when the column is missing too (a pre-guest schema, where no guest can exist) is the answer "not guest". The PR237 boot probe now calls `check_feature` → `_block` for a normal and a guest org on the overlay and on the forward head. Red first, with `AttributeError: type object 'Organization' has no attribute 'is_guest_sandbox'`. New `tests/test_guest_sandbox_rollback_compat.py` (SQLite, both fallback branches, red first). |
| style | `b792c700` | ruff format of the replay migration test. |

Checks for this round: see the end of this section ("Checks, 2026-12-15").

| Part | Commit | What changed |
|---|---|---|
| 1 Risk carry-over | `11903d22` | New **CARRY** disposition. `account_risk_accounting_states` is no longer truncated: in the same transaction, reservations of wiped commands are released, while today's `actual_daily_loss`/`demo_loss_utc_date`, the demo equity-stop baseline/trip day, `daily_locked` and slot counts are kept. These are the columns `demo_v2_claim_refusal` and `enforce_demo_equity_stop` read. `account_safety_epochs` → KEEP. Paper breaker state and `daily_risk_states` are recomputed from the wiped trade tables, so they can't be carried faithfully: `--execute` refuses on a same-day loss/lock/trip/open breaker window unless `--allow-same-day-risk-reset` is given. New seam: `purge_transaction(conn, PurgeOptions)`. |
| 2 Processes, queues, orders | `d4cc6583` | Refuses while any heartbeat or lease is fresh (<120 s): paper worker, exit monitor, watcher, Telegram runtime lease, worker runtime state, watcher leases/heartbeats, Binance lease, legacy worker. Also refuses while another session of the DB role is connected; the API writes no heartbeat, so its pool is the signal. Override: `--allow-running-processes`. Outbox, notifications and `paper_validation_alerts` must be PURGE (guard) and are truncated in the same transaction; the in-memory safety-alert sender only lives in a running process, which the process guard covers. Resting venue orders (DB only): resting `orders`/`exchange_orders`, live `execution_projections`, in-flight `venue_submit_effects`, armed Telegram venue triggers, and a latest `blofin_demo_sync_snapshots` row with a position. Override: `--allow-resting-venue-orders`. |
| 3 CI classification | `725c6734` | `tests/test_fresh_start_purge_migration_classification.py` (focused CI on any migration/models change, no DB). Every metadata table, plus every table the Alembic chain creates at head (static walk), must be in exactly one disposition with a one-line reason. A Postgres test upgrades to head and runs the script's guard. `SOFT_REFERENCES` in the script, plus a Postgres integration test: no kept row has a dangling FK; the surviving soft references are exactly the documented ones. |
| 4 Telegram memory | `2f8c7282` | D: `telegram_update_replay_ledger` (KEEP), claimed before any effect on both paths, 7-day age prune in leased runtime housekeeping, backfill. Save race: `version` + row lock + atomic pending consume. C: typed server-side `trade_ids`, read-time validation, owner binding, purge SANITIZE. |
| Docs | `00553b37` | `AGENTS.md`, `CLAUDE.md`, `docs/telegram_conversation.md`, script docstring. |

**New flags:** `--allow-resting-venue-orders`, `--allow-same-day-risk-reset`, `--allow-running-processes` (the last two print a banner). The existing `--allow-open-positions` is unchanged.

**Migrations:** `c9tgreplay001` adds and backfills the ledger. It keeps the existing `uq_telegram_trade_instructions_update` constraint and its index (Sofien, 2026-12-15). If a replay reaches the instruction insert after ledger pruning, the constraint suppresses a second instruction and the handler skips the action and reply. Downgrade drops the ledger only. `c10tgmemory001` adds `telegram_conversation_state.version` and `.user_id` and clears old chat memory. Head is `c10tgmemory001`.

**Soft references kept by decision (dangling after a purge):** `sfp_spotter_decisions.setup_id`/`candidate_id`, `audit_logs.resource_id`, `telegram_security_action_nonces.resource_id`, `telegram_security_authorization_intents.resource_id`, `experiment_samples.source_record_id`, plus JSON ids in `agent_saved_entries.sources`, `conversation_messages.payload`, `strategy_conversation_proposals.context_refs` and `strategy_lifecycle_events.evidence_snapshot`. In `telegram_activation_send_ledger`, a re-created alert with the same deterministic outbox key is **suppressed** as already sent.

#### Checks (targeted, `Full-Backend: false`, disposable PostgreSQL 16.2 on 127.0.0.1:55611, TZ=UTC)

```sh
uv run --no-sync pytest -o addopts= tests/test_fresh_start_purge.py tests/test_fresh_start_purge_postgres.py tests/test_fresh_start_purge_migration_classification.py   # 104 passed (before part 4)
uv run --no-sync pytest -o addopts= tests/test_telegram_conversation.py tests/test_telegram_conversation_guards.py tests/test_telegram_trade_instructions_inbound.py         # 162 passed
uv run --no-sync pytest -o addopts= <10 other telegram conversation/control/instruction files>                                                                           # 380 passed
uv run --no-sync pytest -o addopts= tests/test_telegram_update_replay.py                                                                                                  # 22 passed
uv run --no-sync pytest -o addopts= <store/alerts/card PG, migration_safety, 3 purge files, replay migration, 5 runtime neighbours>                                       # 249 passed
uv run --no-sync pytest -o addopts= <all 50+ tests/*migration*|*alembic* files> tests/test_paper_worker_supervisor.py tests/test_frontier_remediation.py                    # 119 passed, 5 skipped (env names)
same 5 skipped files with EXPERIMENT_/BLOFIN_ACTIVITY_/KNOWLEDGE_POSTGRES_URL set                                                                                          # 9 passed
uv run --no-sync ruff check . && uv run --no-sync ruff format --check .   # clean
uv run --no-sync mypy                                                    # no issues, 79 files
```

Mutants (applied, run, restored): router skips the ledger, legacy claims after its effects, whole-array save, consume ignores revision, sanitize keeps legacy turns. All were KILLED.

#### Not done / open decisions for Sofien

- Not run locally: the full backend suite (CI `backend-full` is the gate). The `PR237_ROLLBACK_POSTGRES_URL` tests now run locally (2026-12-15).
- `c9tgreplay001` preflight **fails the upgrade** if a Telegram instruction from the last 7 days can't be attributed to exactly one chat. Check staging before deploying (read-only count), or decide to relax it.
- Paper same-day risk is refused, not rebased. A rebase (carrying the equity distance across the wipe) is possible but duplicates risk logic in the script.
- `--allow-open-positions` / `--allow-resting-venue-orders` keep `actual_notional` charged in the carried ledger until it is reconciled by hand.
- ~~Existing chat memory is dropped on deploy~~ Decided (Sofien, 2026-12-15): `c10tgmemory001` clears it, see above.
- Decided (Sofien, 2026-12-15): a fresh start purges open-trade chat threads too. There is no keep-active-trade-thread exception.
- Journal-trade refs are checked by organization only; instruction refs by organization and owner.
- The script's sanitize SQL and the app resolver implement the same rule separately (the script has no app imports).
- `run_backend_focused.py` doesn't select `tests/test_fresh_start_purge*.py` on a change to `backend/scripts/fresh_start_purge.py` alone. The migration-named classification test does run on every schema change.
- 8 pre-existing mypy errors in `telegram_conversation/` (outside the strict set) are untouched.
- Open after the 2026-12-15 round: `organization_is_guest` without the model attribute calls the inspector once per quota block (rollback target only, negligible). `not_guest_organization` (worker scans) still needs the attribute; it isn't shipped in the rollback overlay, so the old package never calls it.
- The merge keeps `telegram_conversation_state` as SANITIZE (this branch's approved design), not #709's interim PURGE. Flip it only on Sofien's word.

#### Checks, 2026-12-15 (targeted, `Full-Backend: false`, throwaway PostgreSQL 16 on 127.0.0.1:55710, server TZ=UTC)

`AT028_POSTGRES_URL`, `EXPERIMENT_TEST_POSTGRES_URL`, `BLOFIN_ACTIVITY_TEST_POSTGRES_URL` and `PR237_ROLLBACK_POSTGRES_URL` all point at the same throwaway DB. Run from `backend/`, one pytest process at a time:

```sh
uv run --no-sync pytest -o addopts= --timeout=300 --timeout-method=thread <24 files: 3 fresh_start_purge*, telegram_conversation* (4), telegram_trade_instructions* (10), telegram_update_replay, telegram_replay_migration, migration_safety, pr237_migration_aware_rollback, guest_sandbox_rollback_compat, guest_cleanup_trigger_exemption_postgres, agent_voice_hands_free, decision_judge>   # 738 passed, 0 skipped
uv run --no-sync pytest -o addopts= tests/test_guest_demo.py tests/test_blofin_demo_snapshot_worker.py tests/test_guest_sandbox_rollback_compat.py   # 207 passed
uv run --no-sync pytest -o addopts= <the other 17 tests/*migration*|*alembic* files>                                                                  # 64 passed
uv run --no-sync ruff check <37 .py files changed vs origin/main> && uv run --no-sync ruff format --check <same>                                       # clean
uv run --no-sync mypy                                                                                                                                 # no issues, 79 files
```

Red first: 2a 3 failed → pass; 2c the PR237 test failed with the `AttributeError` → pass, and the SQLite tests 2 failed → pass. 2b passed on the first run (the behaviour already existed); the KEEP mutant fails both 2b tests.


### PR #709: the 153 pre-existing full-backend failures on `main`

Based on `main` `993198de`. The failures are listed in `main-failed.txt` and the run is `r5-full.log` (CI `backend-full`, postgres:16). All 153 reproduced locally: 153 failed, 231 passed across the 18 files. After the fix, the same 18 files give **384 passed, 0 failed**.

There are no migration changes: Alembic order is correct. `execution_receipts` is created in `4f0a2c9b71e8`, an ancestor of both `b7guestdemo001` and `c2guestcleanup001`, and there is a single head (`c8weekreview001`). Nothing here touches staging. The migration copy in `c2guestcleanup001` is unchanged, and `test_migration_sql_is_the_fixed_copy_of_the_module` still passes.

| # | Symptom (count) | Root cause | Fix | Commit |
|---|---|---|---|---|
| 1 | `relation "execution_receipts" does not exist` (103) | Not a migration problem. The `Base.metadata` `after_create` hook (`install_historical_immutability`) calls `install_guest_sandbox_delete_guard`, which created `trg_execution_receipts_guest_sandbox_reassign` unconditionally. The narrow `postgres_persistence` template has `organizations` but no `execution_receipts`. | The lenient `create_all` path now creates reassign triggers only on parents that exist. `install_statements()` with no arguments (the migration copy) is unchanged. | `d62c79ce` |
| 2 | `column "is_guest_sandbox" of relation "organizations" does not exist` (2) | `test_manual_demo_migration` and `test_trendpulse_screening_migration` upgrade to an older revision, then seed through shared ORM fixtures. `Organization.is_guest_sandbox` has a client default, so the ORM INSERT names a column the older schema lacks. It is not the same root cause as #1. | New `tests/support/tenancy_rows.py` inserts `(id, name)` only, and server defaults fill the rest (non-guest). Used by `phase7_postgres.seed_phase7_tenancy` and `experiment_fixtures.World`. | `e94d7eb4` |
| 3 | `GuestSandboxBlockedError` (34) + 3 related assertion/IndexError failures in `test_blofin_demo_snapshot_worker.py` (40 total in the file) | The guard is right. `sync` and the manual mirror call `ensure_not_guest_organization` first (#608). A bare `MagicMock()` session returns a truthy mock from `scalar()`, so the guard fails closed. The `SimpleNamespace` session in `_fresh_internal_cycle` has no `scalar`. | Test doubles now answer only the `is_guest_sandbox` lookup with `False`. The guard is unchanged and still covered on a real DB by `test_guest_demo.py::test_exchange_services_refuse_a_guest_organization`. | `cf62647b` |
| 4 | `HTTPBearer.__call__() missing ... 'request'` (4) | This is a production bug too: every WebSocket route failed. `guest_sandbox_gate` is an app-wide dependency (`FastAPI(dependencies=...)`), so it also runs on WebSocket routes. It took a `Request` and `Depends(HTTPBearer)`, which FastAPI cannot supply in a WebSocket scope. | The gate and the bearer take `HTTPConnection`, and the bearer subclass keeps `scheme_name="HTTPBearer"`, so OpenAPI is unchanged. A guest token on any WebSocket is refused (fail closed). New tests in `test_guest_demo.py`. | `b6c7fe32` |
| 5 | `test_fresh_start_purge` (2) | `telegram_conversation_state` (#670) is not classified in `scripts/fresh_start_purge.py`. | Classified as **PURGE**: owner-chat memory whose turns can cite erased trades. Update dedupe stays in the kept `telegram_activation_inbound_cursors`. **Owner decision:** flip it to KEEP if Sofien wants chat memory kept. | `6321fd4e` |
| 6 | `test_guest_cleanup_trigger_exemption_postgres` downgrade (1): `telegram alert rows exist` | `c6telegramalert001` downgrade refuses while `kind='alert'` rows exist, and the guest seed now contains sample alerts. | The test deletes the alert rows first (the migration's documented step). The table is dropped by `c4` in the same downgrade anyway. The migration guard is unchanged. | `49f1bdd4` |
| 7 | `test_pr237_migration_aware_rollback` (1): `No module named app.core.guest_sandbox` | The rollback overlay copies the current `quota_service.py` into the reviewed-base tree, and it now imports `app.core.guest_sandbox`. | `QUOTA_COMPATIBILITY` also ships `src/app/core/guest_sandbox.py`, which needs only `app.core.errors` at import time. | `49f1bdd4` |

Total: 103 + 2 + 40 + 4 + 2 + 1 + 1 = 153.

Griller C1: Both voice WebSocket routes now reject guest tokens from the first JSON message through the shared voice ledger, before budget admission or provider contact. Regression tests cover guest refusal and regular-user admission without an Authorization header.

#### Checks (targeted, `Full-Backend: false`)

These ran on a disposable PostgreSQL **16.2** (pgserver binary, port 55531, schema `alphatrade_test`). It used the same env names as `ci.yml` `backend-full`, all set to `postgresql+psycopg://alphatrade:alphatrade@localhost:55531/alphatrade_test`: `AT028_POSTGRES_URL`, `EXPERIMENT_TEST_POSTGRES_URL`, `BLOFIN_ACTIVITY_TEST_POSTGRES_URL`, `PR237_ROLLBACK_POSTGRES_URL`. Run from `backend/`:

```sh
uv run --no-sync pytest -o addopts= --timeout=300 --timeout-method=thread -rfE <the 18 files of main-failed.txt>   # before: 153 failed, 231 passed; after: 384 passed
uv run --no-sync pytest ... <11 cause-1 files>                         # 169 passed
uv run --no-sync pytest ... tests/test_blofin_demo_snapshot_worker.py   # 115 passed
uv run --no-sync pytest ... tests/test_agent_realtime_routes_postgres.py # 5 passed
uv run --no-sync pytest ... tests/test_manual_demo_migration.py tests/test_trendpulse_screening_migration.py  # 6 passed
uv run --no-sync pytest ... tests/test_guest_cleanup_trigger_exemption_postgres.py  # 18 passed
uv run --no-sync pytest ... tests/test_pr237_migration_aware_rollback.py           # 2 passed
uv run --no-sync pytest ... tests/test_fresh_start_purge.py                          # 69 passed
uv run --no-sync pytest ... tests/test_guest_demo.py                                 # 86 passed (2 new)
uv run --no-sync pytest ... <238 neighbouring files, 12 serial chunks of 20>         # 4099 passed, 0 failed, 0 skipped
uv run --no-sync ruff check <changed files> && uv run --no-sync ruff format --check <changed files>   # clean
uv run --no-sync mypy                                                                 # no issues, 78 files
```

The neighbouring files are every test file that imports or uses `experiment_fixtures`, `phase7_postgres`, `postgres_persistence`, `guest_sandbox_delete_guard`, `historical_immutability`, `security.guest`, `agent_voice`, `websocket_connect`, `blofin_sync_service`, `BloFinDemoManualMirror`, `fresh_start_purge` or `create_app(`, minus the 18 files above.

Local environment notes. These are not code issues, but they explain false failures seen along the way:

- The Postgres server timezone must be UTC, as in the CI container. With a CET server, 4 `agent_capture`/`agent_realtime_persistence` tests compare `+01:00` with `Z` and fail.
- Never run two pytest processes against the same server: both use worker id `master`. One process's session cleanup drops `at_tpl_master_*` and can leave `alphatrade_test` dropped for the other.

#### Not done / next

- I did not run the full 11k suite locally. CI `backend-full` is the gate (`Full-Backend: true` once it is green).
- ~~Latent: `organization_is_guest` raises on the PR237 rollback package.~~ Fixed on PR #710 (`dcb46a62`); Sofien confirmed the rollback target is still supported.

### PR #706: judge follow-ups (pending)

Branch `claude/judge-followups`, PR #706, based on `main` `1d034ee7` (the merged LLM judge, #679). `origin/main` at `69ea67bf` (squash-merged #682, Langfuse tracing) is merged in with a merge commit (task-authorized; no rebase, no force). The merge and the #682 follow-up below are committed locally only, **not pushed**.
It closes Griller's non-blocking conditions C1-C3 from the #679 round-2 review (`/workspace/griller/alphatrade-pr679-round2-2026-12-14.md`).
It also makes the gate CLI report malformed input as a FAIL line instead of a traceback. No labels changed, no live or paid calls, and nothing in trading or risk code was touched (`app/services/risk/` and the other hot files are untouched).

#### What changed

- **C1, pinned hard-check ids.**
  - `Baseline` gains a required `risk_fail_items` field (non-empty, unique). `evaluation/baselines/decision_judge_baseline.json` lists the 7 items labelled `risk_rules_respected = fail`.
  - The gate (`gate.unpinned_risk_failures`, called from `run_gate`) fails when a pinned id is missing from the golden set or no longer labelled a risk failure. This holds even when the replay entry is edited to match and even when the baseline's item count is refreshed.
  - `--update-baseline` keeps the pinned ids and only adds new ones. Shrinking the set takes a hand edit of the baseline file and of `PINNED_RISK_FAIL_ITEMS` in the test.
  - The test `test_expected_risk_failures_are_exactly_the_pinned_seven` pins the exact set: adding or removing a K-fail label fails it.
- **C2, rationale blind spot: documented, not patched.**
  - The 8 rationale-fail labels say the cited data does not show the sweep and reclaim the rationale claims.
  - The 13 `sfp-r1-loss-*` items have the same gap but are labelled pass, because their F1-F3 VWAP verdict is grounded.
  - A rule that separates the two groups would have to key on which fields are present. That fits the labels instead of grading the rationale, so I did not add one.
  - `docs/evaluation.md`, `evaluation/golden_set_review.md` and `AGENTS.md` now state that the reference grader detects none of the 8, that rationale agreement 0.70 is only the share labelled pass, and that only a live run gives evidence on `rationale_supported`.
  - `test_reference_grader_detects_no_rationale_failure_and_the_docs_say_so` pins both the behaviour and the doc statement.
- **C3, boundaries and fail-closed.**
  - Leverage exactly at the cap and notional exactly at the cap (5 x 100 = 500 = 5% of 10,000, also written as decimals) pass risk. Just over either cap fails.
  - Added `test_decision_judge_builds_its_router_with_fail_closed_true`, which spies on `ModelRouter.__init__` and pins the `fail_closed=True` argument directly.
- **Malformed CLI input.** `evaluate_decision_judge.py` catches `OSError`/`ValueError` (pydantic `ValidationError` and `StaleReplayError` are `ValueError`s). It prints `FAIL malformed or unreadable input: ...` and the FAIL summary line, then exits 1. Tested cases: empty file, bad JSON, wrong replay schema, empty golden set, incomplete baseline, missing file and a fractional score.

#### Note on Griller's J10

I reproduced Griller's exact J10 mutant (`fail_closed=True` -> `False` in `judge.py`, from `muts679r2b.json`). On `1d034ee7`, before this branch's changes, the existing `test_judge_router_is_fail_closed_with_no_deterministic_stand_in` already **fails** under it, at `assert result.unavailable is True`. Deleting the argument fails it the same way. I could not reproduce the "SURVIVED" result. A likely cause is that Griller's mutant run used a test selection that left this test out, but that is not confirmed. The new constructor-level test pins the argument anyway.

#### Files

- `backend/src/app/decision_judge/gate.py`
- `evaluation/evaluate_decision_judge.py`
- `evaluation/baselines/decision_judge_baseline.json` (adds `risk_fail_items`; metrics unchanged)
- `backend/tests/test_decision_judge.py`
- `docs/evaluation.md`, `docs/ci-local.md`, `evaluation/golden_set_review.md`
- `AGENTS.md` (judge-gate paragraph; tracing paragraph: fail-open rule and the skip-without-extra note); `CLAUDE.md` unchanged (it defers to `AGENTS.md`; nothing in it conflicts)
- `backend/tests/test_langfuse_tracing.py` (#682 follow-up, below)
- `HANDOFF_PR.md`

#### Checks run (targeted only, `Full-Backend: false`)

```sh
uv run --no-sync pytest -p no:cacheprovider tests/test_decision_judge.py      # 102 passed (was 64 on 1d034ee7)
uv run --no-sync ruff check src/app/decision_judge/gate.py tests/test_decision_judge.py ../evaluation/evaluate_decision_judge.py          # All checks passed
uv run --no-sync ruff format --check src/app/decision_judge/gate.py tests/test_decision_judge.py ../evaluation/evaluate_decision_judge.py # 3 files already formatted
```

From the repo root: `make eval-judge`: `Decision judge gate (replay): PASS`, exit 0.

Mutants (each applied to the working tree, `tests/test_decision_judge.py` run, then reverted; `git status` clean of them afterwards):

| id | mutant | result |
|---|---|---|
| J10 | `judge.py` `fail_closed=True` -> `False` | KILLED (2 tests) |
| J10b | `judge.py` `fail_closed=True` line deleted | KILLED (2 tests) |
| G8 | leverage `>` -> `>=` | KILLED (boundary tests) |
| G9 | notional `>` -> `>=` | KILLED (boundary tests) |
| P1 | pinned-id check removed from `run_gate` | KILLED (14 relabel + 7 removal + 1 update-baseline test) |
| P2 | `--update-baseline` drops the existing pin | KILLED |
| M1 | CLI catches only `KeyError` | KILLED (malformed-input tests) |

#### Griller's #682 follow-up conditions (closed in this PR)

- **Direct fail-open tests for `mark_error` and `record_model_attempt`** (`backend/tests/test_langfuse_tracing.py`, 10 new test cases, 37 -> 47):
  - `test_mark_error_fails_open_when_span_client_raises[set_attributes|set_status|add_event]`: the span method raises; `mark_error` returns `None` and logs `langfuse_tracing_failed` with `operation=mark_error`, without the exception text.
  - `test_mark_error_failure_inside_span_keeps_the_callers_exception[...]`: `trace_span` calls `mark_error` from its `except BaseException` handler; the caller's own `ValueError` still propagates (`failure.value is original`).
  - `test_mark_error_failure_keeps_failed_router_result`: with both tiers failing and `Span.set_status` raising, the `ModelTaskResult` (content, tokens, cost, fallback, failure category, attempts) equals the run with a working tracer.
  - `test_record_model_attempt_fails_open_when_tracer_raises`: `Tracer.start_span` raises; a direct call returns `None` and logs `operation=record_model_attempt`.
  - `test_record_model_attempt_failure_keeps_router_result[no fallback|fallback]`: only `llm *` generation spans fail; the router result equals the baseline, one warning per attempt, no `llm` span exported, the `model_task` span still exported.
  - Mutants (applied to `tracing.py`, file run, restored; `cmp` against the backup confirmed restoration):

    | mutant | result |
    |---|---|
    | `@_best_effort` removed from `mark_error` (drops its fail-open try/except) | KILLED (7 tests, all new; the pre-existing tests let it survive) |
    | `@_best_effort` removed from `record_model_attempt` | KILLED (3 tests) |
- **`test_large_saved_note_lookup_reaches_playback` timeout: the GC root cause is a hypothesis.** The #682 commit message says a full-suite prefix "reproduced a 1.069s generation-2 collection" and added `gc.collect()` before the one-second delegation window. That a ~1.07 s GC pause caused the timeout is a hypothesis, not an established root cause. Griller measured the test at 0.51 s on `main` and 0.52 s on the #682 branch, so tracing added no measurable cost. The `gc.collect()` stays as test hygiene (it removes one source of timing noise); it is not a proven fix.
- Environment note: this worktree's venv lacked the `tracing` extra, so `tests/test_langfuse_tracing.py` first reported `1 skipped`. I ran `uv sync --offline --extra dev --extra tracing` before the counts below. `AGENTS.md` now says that a skip there proves nothing.

#### Checks on the merge head (targeted only, `Full-Backend: false`, from `backend/`, `TZ=UTC`)

```sh
TZ=UTC uv run --no-sync pytest -p no:cacheprovider tests/test_langfuse_tracing.py   # 47 passed
TZ=UTC uv run --no-sync pytest -p no:cacheprovider tests/test_decision_judge.py     # 102 passed
TZ=UTC uv run --no-sync pytest -p no:cacheprovider tests/test_model_defaults_consistency.py tests/test_config.py  # 36 passed
uv run --no-sync ruff check  src/app/observability/tracing.py tests/test_langfuse_tracing.py src/app/decision_judge/gate.py tests/test_decision_judge.py ../evaluation/evaluate_decision_judge.py  # All checks passed
uv run --no-sync ruff format --check <same 5 files>   # 5 files already formatted
uv run --no-sync mypy tests/test_langfuse_tracing.py  # no issues in 1 source file
```

From the repo root: `make eval-judge`: `Decision judge gate (replay): PASS`.

The neighbouring files are every test file that imports or uses `experiment_fixtures`, `phase7_postgres`, `postgres_persistence`, `guest_sandbox_delete_guard`, `historical_immutability`, `security.guest`, `agent_voice`, `websocket_connect`, `blofin_sync_service`, `BloFinDemoManualMirror`, `fresh_start_purge` or `create_app(`, minus the 18 files above.

Local environment notes. These are not code issues, but they explain false failures seen along the way:

- The Postgres server timezone must be UTC, as in the CI container. With a CET server, 4 `agent_capture`/`agent_realtime_persistence` tests compare `+01:00` with `Z` and fail.
- Never run two pytest processes against the same server: both use worker id `master`. One process's session cleanup drops `at_tpl_master_*` and can leave `alphatrade_test` dropped for the other.

#### Not done / next

- Full backend gate not run (targeted only, as the task asked). `main` has 153 pre-existing full-backend failures; those come first, then run the gate once on the merge-ready head and record `Full-Backend: true`.
- Not pushed. Griller re-review on the final head is required before merge. The paid live baseline waits on Sofien confirming the 27 golden labels (including the 7 K-fail and 2 injection items); C4 (cap the live run, read verdicts before recording) applies to that run. Both belong to the paid-run step, not to this PR.
- Agent Reports (Notion): this session had no Notion access. The report is in the final message for the orchestrator to file.
- Demo parity: not applicable (no user-facing feature).

### PR #682: Langfuse tracing (merged: squash-merged to `main` as `69ea67bf`)

Kept for the record; the text below describes the branch before merge. Its open items that #706 closes are under "Griller's #682 follow-up conditions" above.

Codex continued the interrupted Langfuse tracing track on `claude/langfuse-tracing`. The coordinator owns the push, draft PR, and review. The backend full gate is pending merge review.

#### What changed

- `backend/src/app/observability/tracing.py` initializes an optional OpenTelemetry provider and sends scrubbed batches to self-hosted Langfuse over OTLP/HTTP. The default preserves prompt provenance and withholds prompt and completion text. Account identifiers and credentials are scrubbed before export. Tool payloads, embedding text, and voice audio and transcripts stay out of traces.
- `agents/graph.py`, `interactive_agent/turn_runtime.py`, and `telegram_conversation/router.py` trace turns, nodes, capture, and Telegram intent handling. `services/model_router.py` traces logical model tasks and provider attempts using existing usage, cost, and fallback records. `tools/registry.py` traces registry calls. The candidate-alert gateway renders deterministic alerts.
- `providers/llm.py`, `providers/embeddings.py`, and `services/narrative_service.py` cover the remaining direct provider probe, embedding, and legacy narrative paths. `agent_voice/` and `api/routes/agent_voice.py` trace both voice routes and reuse existing usage receipts. The voice execution-import boundary test still passes.
- `main.py`, the worker and Telegram entry points, and the capture evaluator configure tracing from Settings. Config and env examples retire the unused LangSmith key. `backend/pyproject.toml`, `backend/uv.lock`, and `Makefile` add the optional dependencies and local commands.
- `docs/observability.md`, `AGENTS.md`, and `deploy/langfuse/` cover configuration, local setup, and limitations. `CLAUDE.md` already delegates to the canonical `AGENTS.md`. This backend-only observability change has no user-facing surface or guest demo variation.

#### Enable locally

1. Copy `deploy/langfuse/.env.example` to `deploy/langfuse/.env` and fill in the local placeholders. Run `make langfuse-up` and create a project in the local UI at `http://localhost:3100`.
2. Set `LANGFUSE_ENABLED=true`, `LANGFUSE_HOST=http://localhost:3100`, and the local project key variables in the backend environment. Leave `LANGFUSE_EXPORT_PROMPT_TEXT=false` for provenance-only tracing.
3. From `backend/`, run `uv sync --extra dev --extra tracing` and restart the API or worker. From the root, run `make test-tracing` for in-memory validation and `make langfuse-down` to stop the stack.

#### Validation

The commands below run from `backend/` unless otherwise noted.

```bash
uv run --offline --no-sync pytest -rs --tb=short \
  tests/test_langfuse_tracing.py tests/test_model_defaults_consistency.py \
  tests/test_config.py tests/test_phase2_model_router.py tests/test_llm_cost_config.py \
  tests/test_agent_graph.py tests/test_agent_graph_compile_once.py tests/test_tool_registry.py \
  tests/test_provider_integration.py tests/test_providers_status.py \
  tests/test_at013_provider_fail_closed.py tests/test_narrative.py \
  tests/test_narrative_strict_schema.py tests/test_agent_capture.py \
  tests/test_agent_capture_strict_schema.py tests/test_agent_provider_evaluation.py \
  tests/test_interactive_agent_foundation.py tests/test_agent_voice_gate.py \
  tests/test_agent_voice_hands_free.py tests/test_agent_voice_knowledge_retrieval.py \
  tests/test_telegram_conversation.py tests/test_telegram_conversation_routing.py \
  tests/test_telegram_conversation_guards.py tests/test_uvicorn_access_log_redaction.py
```

497 passed and 36 skipped on the first clean run. The 36 skips required disposable PostgreSQL and were exercised in the next command.

```bash
EXPERIMENT_TEST_POSTGRES_URL="$fixture_dsn" uv run --offline --no-sync pytest -rs --tb=short tests/test_agent_provider_evaluation.py tests/test_agent_voice_knowledge_retrieval.py
uv run --offline --no-sync pytest --tb=short tests/test_langfuse_tracing.py tests/test_model_defaults_consistency.py
uv run --offline --no-sync mypy
uv run --offline --no-sync mypy src/app/observability/tracing.py tests/test_langfuse_tracing.py src/app/core/config.py src/app/services/cost_estimator.py src/app/services/llm_cost_startup.py
uv lock --check --offline
```

- The PostgreSQL rerun passed all 77 tests, including the 36 earlier skips, against a disposable loopback `postgres:16` container. The tracing and settings rerun passed all 27 tests.
- The configured strict mypy gate passed on 76 sources. The explicit tracing, config, and cost check passed on five sources. An expanded strict check over all 26 changed Python files showed the same 62 baseline diagnostics in existing voice and tool code, with zero new diagnostics.
- From the repo root, `git ls-files -m -o --exclude-standard -z -- 'backend/*.py' | xargs -0 -r backend/.venv/bin/ruff check` and the same file list piped to `backend/.venv/bin/ruff format --check` passed on all 26 Python files. `git diff --check` passed. The locked dependency graph resolved 106 packages offline.
- Parsed the separate Compose YAML and checked six services, loopback-only published ports, and disabled usage telemetry. The OTLP transport test decoded a scrubbed protobuf request and verified redirects are disabled without opening a socket.
- `gitleaks git --staged --redact --no-banner` reported zero leaks.
- During iteration, the extra `pytest --disable-socket` flag conflicted with the suite's existing loopback allowlist, yielding 496 setup errors. The rerun used the repository's built-in network guard. One intermediate regression run caught the voice dependency boundary failure, which was fixed and revalidated.

#### Known gaps and next steps

- Starting the Langfuse stack and rendering a trace in its UI are not established. Docker Compose was unavailable on this host. The first end-to-end check should use the separate local stack with tracing enabled and mock providers.
- Pattern redaction can miss unlabeled arbitrary private text. Leave prompt text export off unless performing controlled local debugging. SDK-internal retries share an attempt span, and GPT Live receipts report session-wide duration and cost.
- Before requesting merge review, the coordinator should run the full backend gate on the review head, check the local Langfuse UI, and submit the head for Griller review.

#### Update 2026-12-09 (Claude Code)

Done:
- **Langfuse secrets before first start** (`docs/observability.md` "Secrets before first start", `deploy/langfuse/.env.example` header, compose header comment): every `CHANGEME` must be replaced before the first `make langfuse-up`. `SALT`, `ENCRYPTION_KEY` (exactly 64 hex chars) and `NEXTAUTH_SECRET` each come from `openssl rand -hex 32`. A `CHANGEME` `ENCRYPTION_KEY` makes `http://localhost:3100` answer HTTP 500. `LANGFUSE_PG_PASSWORD`, `CLICKHOUSE_PASSWORD`, `MINIO_ROOT_PASSWORD` and `REDIS_AUTH` must be set before the first start, because the named `langfuse_*` volumes keep their initial values. Changing them later means `make langfuse-down` and deleting those volumes, which wipes local traces.
- **Merged `origin/main`** into the branch (no conflicts) and ran the full backend gate on the merged head. Results are in the "Update 2026-12-13" section below.

Still open:
- **Langfuse UI trace check:** start the local stack, enable tracing with mock providers, and confirm a trace renders at `http://localhost:3100`. Not established; this host has no Docker.
- **Griller review** on the final head SHA.
- **Merge OK** from Sofien.
- `HANDOFF.md` / `CHANGELOG_SESSION.md` (70-handoff) were not regenerated in this run, and the Notion Agent Reports entry was not filed (no Notion access).

#### Update 2026-12-14 (Codex, PR #682 Griller round 1)

Fetched and merged `origin/main` at `32f3935045ae9f469cd1a6c36245bac321378e89`.
The merge was conflict-free. Commit and verification are local.

- E1. Span start, attribute conversion and writes, error marking, end, and export failures log warnings without changing application control flow. The tool regression injects a failure after execution and checks the tool ran once and returned its result. Voice generation uses the same guarded span end.
- E2–E3. Plaintext OTLP is limited to `localhost`, `127.0.0.0/8`, and `::1`. All other collectors require HTTPS. Prompt and completion text export requires `ENVIRONMENT=local`. Tracing and text export default off.
- E4. Explicit shutdown and process exit wait up to `LANGFUSE_SHUTDOWN_TIMEOUT_SECONDS` (default 3 seconds) for queued spans. Both paths were tested with a loopback collector that accepts connections and never replies.
- E5–E6. Trace export redaction covers the additional credential formats and bytes. Prompt SHA-256 provenance is retained. Tests verify that URL userinfo is refused, exception messages stay out of exported spans, and OTLP redirect and error response bodies are blanked.

Validation ran from `backend/`:

| Command | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| `uv run pytest tests/test_langfuse_tracing.py tests/test_guardrails.py tests/test_config.py tests/test_model_defaults_consistency.py` | 84 | 0 | 0 |
| `PYTEST_ADDOPTS=-v uv run pytest tests -q -k "trac or langfuse or redact or config"` | 670 | 2 | 54 |
| `TZ=UTC PYTEST_ADDOPTS=-v uv run pytest tests -q -k "trac or langfuse or redact or config"` | 672 | 0 | 54 |

The two failures were UTC timestamp assertions in `test_equity_stop_carry_trace.py`.
They reproduced on clean merged baseline `8b2ea836` (24 passed, 2 failed) and
passed with `TZ=UTC uv run pytest tests/test_equity_stop_carry_trace.py` (26 passed).
Ruff lint and format checks passed on all eight changed Python files. The staged
diff passed `git diff --cached --check` and `gitleaks git --staged --redact --no-banner`.

Pending for merge review are the full backend gate, the local Langfuse UI ingestion
check, Griller's verdict on the final head, and Sofien's merge approval.

#### Griller follow-up

Codex owns the local PR #682 merge and trace export follow-up across the merge
files, `backend/src/app/observability/`, and targeted backend tests.

Merged `origin/main` at `1d034ee7` locally, retaining both the tracing and
judge settings and Makefile targets.

The exporter applies E5 patterns to a copy of each span before sending it to
Langfuse. Audit redaction and application logging use the same implementation
as `main`. A PostgreSQL regression test checks manual-demo receipt persistence
and verification with tracing both enabled and disabled.

The focused backend run passed 377 tests, and the PostgreSQL 16.2 run passed 194
tests in UTC, with zero failures or skips in both. The offline judge gate passed
with 27 replay items. Ruff lint and format checks passed on all 15 Python files
changed by the merge and follow-up.
