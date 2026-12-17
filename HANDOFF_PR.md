## Handoff

### Branch `claude/outside-monitoring`: audit item 5, outside monitoring (state 2026-12-17)

Off main `33fa8f14`. Local commits only: **not pushed, no PR**. Nothing ran against a real database, BloFin or Telegram. Tests use SQLite in memory and a fake Telegram sender.

**Code head:** `0d789368bdd977484f141f1bcce881be8bdcfa7c` (this handoff file is the one commit on top of it).

| Commit | What |
|---|---|
| `dce5bb5f` | Failing tests first (`ImportError: cannot import name 'outside_monitoring'`). |
| `4fb49edb` | Implementation (below). One test expectation fixed: the BloFin wrapper reads its clock once per attempt, not on backoff cycles. Added one test for the staging-only watch. |
| `0d789368` | Docs: `docs/outside_monitoring.md` (UptimeRobot free-plan setup), link in `docs/README.md`. |

**Audit IDs:** O8-01, O8-05, A1-05 and O8-12 are not in this repo (`docs/audits/` has the 26 Nov and 1 Dec reports, and neither contains them) and not anywhere under `~/Developer`. I worked from the task's problem statement. Map each ID to the items below before closing it.

#### What was built

1. **Worker heartbeat + last successes (no migration).** The worker already wrote a `paper_worker` row to `controlled_runtime_status` every loop. Two more rows go in the same component-keyed table:
   - `blofin_demo_ok`: time of the last demo snapshot read where BloFin answered (status `ok` or `snapshot_degraded`).
   - `telegram_poll_ok`: time of the last `getUpdates` call that answered (inbound lane, projection pass or enrollment). Comes from the new `TelegramPaperRuntime.last_poll_ok_at`.

   Each row is written at most once per 30 s, and write errors are logged by type and swallowed. At boot, an armed worker deletes the row of any part it does not run, so a part that is switched off stops being checked.
2. **`GET /health/deep`** (no auth; guests are already covered by the `/health` prefix). Checks `database`, `worker_heartbeat`, `blofin_demo` and `telegram_poll`. Returns 200 `{"status":"ok","failing":[],...}`, or 503 with failing names (`database_down`, `<check>_stale`, `<check>_missing`). The body holds only `status`, `failing`, `checks` (name→state) and `timestamp`. It has no ids, ages, hosts or exception text, and is sent with `Cache-Control: no-store`. BloFin is checked when the API has `BLOFIN_DEMO_SNAPSHOT_SYNC_ENABLED` or the worker has written its row. Telegram is checked when the API has `TELEGRAM_INBOUND_MODE=polling` or the worker has written its row. This matters because the API and worker env vars differ in `render.yaml`. The route itself is read-only and sends nothing.
3. **Alerts.** They go only to the existing safety-alert chat through `deliver_safety_alert` (`TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`). No new recipient. Each incident sends one message when it opens and one "Back to normal" when it closes, and each incident gets its own dedup key.
   - API: an async task (`start_heartbeat_watch` in the lifespan, **staging/production only**, every `DEEP_HEALTH_ALERT_INTERVAL_SECONDS`) checks heartbeat age. The incident state lives in the row-locked `incident:worker_heartbeat` row, so several API instances send it once. If the send fails while Telegram is configured, the state is restored and the next check retries. While the API cannot read its own database it does nothing.
   - Worker, database: the end-of-loop heartbeat write is the probe. After `PAPER_WORKER_DB_FAILURE_ALERT_LOOPS` failed writes in a row it alerts, and the first write that succeeds sends the recovery. The state is kept in memory, since a database the worker cannot reach cannot hold its ledger.
   - Worker, BloFin demo: after `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS` failed snapshot reads in a row (`snapshot_sync_failed` / `snapshot_unavailable` or an exception) it alerts. Skipped and backoff cycles don't count.
   - Six new codes are in `TELEGRAM_SAFETY_DEFAULT_CODES`: `worker_heartbeat_incident/_recovered`, `worker_database_unreachable/_recovered`, `worker_blofin_demo_unreachable/_recovered`.
4. **Small fixes in scope**
   - `PaperWorkerSupervisor._loop`: an exception outside the cycle (in the `_succeed`/`_fail` bookkeeping or the authority guard) used to end that component's thread silently while the process kept serving. It now logs `paper_worker_loop_error` (component, error type) and keeps looping.
   - `paper_worker_heartbeat_unpublished` now carries `error_type` (it had no detail).
5. **Docs:** `docs/outside_monitoring.md` covers the checks, the alerts, and how to point a free UptimeRobot HTTP(s) monitor (5 min) at `/health/deep`. No account was created.

**New env vars (all with defaults, in `Settings` and `.env.example`):**

| Variable | Default |
|---|---|
| `DEEP_HEALTH_WORKER_MAX_AGE_SECONDS` | 300 |
| `DEEP_HEALTH_BLOFIN_MAX_AGE_SECONDS` | 1800 (snapshot backoff caps at 900 s) |
| `DEEP_HEALTH_TELEGRAM_MAX_AGE_SECONDS` | 600 |
| `DEEP_HEALTH_ALERT_INTERVAL_SECONDS` | 60 (0 = off) |
| `PAPER_WORKER_DB_FAILURE_ALERT_LOOPS` | 5 |
| `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS` | 3 |

**Migration:** none. Only new component rows in `controlled_runtime_status`, so no new tables to classify. The fresh-start purge liveness guard reads named components (`paper_worker`, `paper_exit_monitor`, `watcher`, `telegram`), so the new rows don't block it.

#### Files changed (`33fa8f14..0d789368`)

```
 .env.example                                   |  11 +
 backend/src/app/api/routes/health.py           |  31 ++
 backend/src/app/core/config.py                 |   9 +
 backend/src/app/main.py                        |   4 +
 backend/src/app/schemas/health.py              |   9 +
 backend/src/app/services/outside_monitoring.py | 537 +++++  (new)
 backend/src/app/services/safety_alerts.py      |   6 +
 backend/src/app/services/worker_heartbeat.py   |  42 +-
 backend/src/app/telegram_activation/runtime.py |   5 +
 backend/src/app/workers/paper_worker.py        |  70 +++-
 backend/tests/test_outside_monitoring.py       | 464 +++++  (new)
 docs/README.md                                 |   2 +-
 docs/outside_monitoring.md                     |  62 +++  (new)
 13 files changed, 1238 insertions(+), 14 deletions(-)
```

This is above the ~400-line PR guideline, mostly the new module and its tests. It could be split into (a) stamps + `/health/deep` and (b) alerts if the reviewer wants.

#### Checks (targeted only, `Full-Backend: false`; backend venv `backend/.venv` via `uv venv` + `uv sync --extra dev --frozen`)

```sh
cd backend
PYTHONPATH=src .venv/bin/pytest tests/test_outside_monitoring.py -q -o addopts=
# 25 passed in 16.93s
PYTHONPATH=src .venv/bin/pytest -o addopts= -q tests/test_health.py tests/test_paper_worker_supervisor.py \
  tests/test_worker_heartbeat_write_once.py tests/test_paper_worker_health_log.py \
  tests/test_blofin_demo_snapshot_worker.py tests/test_arming_checklist_291.py tests/test_config.py \
  tests/test_model_defaults_consistency.py tests/test_telegram_enrollment_intake.py \
  tests/test_telegram_order_freshness.py tests/test_telegram_safety_allowlist.py
# 295 passed, 2 skipped in 79.23s
PYTHONPATH=src .venv/bin/pytest -o addopts= -q tests/test_security_audit_fixes.py tests/test_guest_demo.py \
  tests/test_exchange_blackbox.py tests/test_telegram_safety_allowlist.py tests/test_final_product_acceptance.py
# 155 passed, 5 skipped in 380.69s (run before the final commit; touched code unchanged since)
```

`-o addopts=` is there because `pyproject.toml` already sets `-q`, and `-q` twice hides the summary line. Without it, the same command exits 0 and prints no counts.

During the run, three `test_paper_worker_supervisor.py` tests failed because their Telegram runtime fake has no `last_poll_ok_at`. Fixed by reading it with `getattr(..., None)`, so the stamp can never fail a Telegram cycle. Green since.

- `ruff check` (10 changed .py files): All checks passed.
- `ruff format --check`: 10 files already formatted.
- `mypy` (same 10 files): Success: no issues found in 10 source files.

The full backend gate has **not** run. Run it once on the final head before merge.

#### Acceptance criteria

- `/health/deep` 200 when healthy, 503 with failing checks when the heartbeat is stale or the DB is down: `test_health_deep_returns_200_when_everything_is_fresh`, `..._503_when_the_heartbeat_is_stale`, `..._503_when_the_database_is_down` (that last one also asserts no exception text, token, chat id or DSN in the body).
- One alert per incident plus one recovery: `test_one_alert_per_incident_then_one_recovery` (memory and DB ledger), `test_two_api_processes_share_one_incident`, `test_a_failed_send_is_retried_on_the_next_check`, `test_api_watch_alerts_on_a_stale_heartbeat_and_on_recovery`, `test_worker_alerts_after_n_failed_database_loops_then_recovers`, `test_heartbeat_wrapper_counts_failed_heartbeat_writes`, `test_blofin_reachability_alerts_once_and_stamps_success`.
- Migration: none needed.
- No secrets: logs carry error types only; the body carries check names and states only. Every new env var has a default.

#### Follow-ups not done

1. **Audit ID mapping.** The report holding O8-01/O8-05/A1-05/O8-12 is not checked in. Confirm each ID is covered by the items above or still open.
2. **Overlapping pages.** The existing per-component pager (`page_component_failing`, after 5 min of `OperationalError`) can still page alongside the new worker-wide database alert during one outage. The same goes for `/health/paper-worker`'s 15-min-cooldown heartbeat alert if a cron polls it. Fold them into the incident tracker in a follow-up.
3. **Watcher-side BloFin calls** (governed demo orders and reconciliation) don't stamp `blofin_demo_ok`. Only the demo snapshot reader does. With `BLOFIN_DEMO_SNAPSHOT_SYNC_ENABLED=false` the BloFin check is `disabled`.
4. **The API heartbeat watch only runs while the API is up.** On a sleeping or crashed API, only the external checker notices. That's why UptimeRobot (or similar) is still needed. Sofien has to create that monitor; no account was created here.
5. **A disarmed worker writes no heartbeat**, so `/health/deep` is 503 (`worker_heartbeat_missing`) and the API pages once. That is intended, but say so if a disarmed staging worker is ever normal.
6. **Not measured on staging:** the heartbeat write as a DB probe, the `getUpdates` stamp under long polling, and the alert text on a real phone.
7. Notion Agent Report not filed from this session. The coordinator files it from this handoff.
