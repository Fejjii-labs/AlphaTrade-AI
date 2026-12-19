## Handoff

### Branch `claude/ci-exercise-code`: PR CI runs every PostgreSQL test; full suite sharded (state 2026-12-18)

Branched from main `1e239d35`. Commits are local only: **not pushed, no PR**. The plan and
the measurements are in `docs/plans/2026-12-18-ci-exercise-code.md`. Nothing ran against a
shared database. The tests ran on a throwaway `postgres:16-alpine` on `127.0.0.1:5438`,
which was removed afterwards.

**What changed**
- `backend` (PR gate): PostgreSQL 16 service and fixture URLs. The focused tests run with
  `CI=true`, so a PostgreSQL fixture whose URL is missing fails instead of skipping.
- `backend-full`: 8 shards, each with its own PostgreSQL service.
  - Every backend PR runs `-m postgres`, shown as `backend-postgres K/8`: 4,238 tests today.
  - A `full_backend` dispatch runs the whole suite, shown as `backend-full K/8`.
  - `backend-full-gate` checks that the shard reports add up.
- `tests/support/ci_sharding.py`: `--shard`, `--shard-report`, and the automatic `postgres`
  marker. Shards are balanced by `tests/support/test_durations.json`; refresh it with
  `scripts/ci-test-durations.py`.
- bcrypt cost 4 in the pytest process.

**Commands** (from `backend/`, with the fixture URLs from `docs/ci-local.md` exported):
- `uv run pytest -o addopts= -m postgres --shard=K/8` runs one PR shard.
- Drop `-m postgres` to run one slice of the whole suite.

**Needs a hosted run:** the 8-shard timings, the gate on real artifacts, and whether the
`-m postgres` selection gives zero skips over the whole suite.

**Follow-ups**
1. `create_app()` is still the largest per-test cost (about 2.2 s per call; it rebuilds
   about 1,300 routes).
2. A local Redis on `localhost:6379` leaks rate-limit state into tests: the key
   `ratelimit:auth:login:ip:testclient` causes 429s locally. Hosted CI has no Redis.
3. `test_binance_candle_finalization.py::test_both_sfp_scopes_resume_with_actual_post_confirmation_receipt_clocks[postgres]`
   depends on a real 10 s cache. It failed locally on a slow machine (4 calls, expected 2)
   and passes in CI.
4. `DayReview.test.tsx`: unchanged. No captured failure was found in recent failed runs.

---

### Branch `claude/alerts-30min`: outage pages only after 30 minutes (state 2026-12-19)

Branched from main `1e239d35`. Local commits only: **not pushed, no PR**. No real database, BloFin or Telegram was used. Full backend gate not run (`Full-Backend: false`).

**Rule (Sofien, 2026-12-18).** An outage pages Telegram only after `OUTAGE_ALERT_MIN_SECONDS` (new, default 1800) of continuous failure, measured on the wall clock from the first failure. One page per incident, one "back to normal" after a delivered page, nothing when it recovers sooner. Trade alerts are unchanged. Now also in `AGENTS.md` (Product invariants), `CLAUDE.md`, `docs/outside_monitoring.md` and `.env.example`.

| Alert path | Old timer | New timer |
|---|---|---|
| Worker DB streak (`worker_database_unreachable`) | 40 failed loops (~10 min) | 30 min wall clock |
| Worker BloFin demo streak (`worker_blofin_demo_unreachable`) | 4 failed reads (~10.5 min with backoff) | first failed read at or after 30 min |
| API heartbeat watch (`worker_heartbeat_incident`) | first check with heartbeat > 600 s | heartbeat 30 min old (or missing for 30 min) |
| `/health/paper-worker` worker heartbeat (`worker_heartbeat_missing/stale`) | heartbeat > 90 s, repeated every 15 min | same incident as the API watch: once at 30 min |
| `/health/paper-worker` exit-monitor heartbeat (`exit_monitor_heartbeat_missing/stale`) | > 90 s, repeated every 15 min | new `exit_monitor_heartbeat_incident`, once at 30 min, plus recovery |
| Supervisor: Telegram polling | 10 min | 30 min |
| Supervisor: database errors | 5 min (default, never wired to a setting) | 30 min |
| Supervisor: any other component error | 5, 20, 80, 160... cycles (repeated) | once at 30 min |
| Supervisor: Watcher not scanning | 40 / 160 / ... cycles (~20 min, repeated, no recovery) | once at 30 min, plus recovery |
| `market_data_starved` | 5 min | 30 min (no recovery page, as before) |

**Deprecated, ignored, still parsed:** `PAPER_WORKER_DB_FAILURE_ALERT_LOOPS`, `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS`, `PAPER_WORKER_TELEGRAM_FAILURE_PAGE_MINUTES`. Remove them from Render when convenient.

**Not changed (on purpose; need Sofien's call if he counts them as outages):**
- `market_data_banned` and the Bybit failover pair (`market_source_failover_active/ended`): sent when a Binance 418 ban starts (2 min grace for the switch). The state machine has 31 tests; I left it alone.
- `worker_unclean_exit` (OOM kill or crash found at boot) and `worker_memory_watchdog_repeat`: restart events, not continuous failures.
- Risk and trade safety pages: kill switch, daily loss, account equity stop sweep stale/missing/failed, demo trade protection failed, demo equity unreadable, reconcile window full (mandatory codes).
- `blofin_live_key_expiring` (asked to leave), `blofin_live_key_refused`, `blofin_live_window_skipped`, `blofin_demo_mirror_page_cap`, `database_storage_high`, `worker_config_degraded`; `arming_refused` and `degraded_repeat` are logs-only.

**Known gaps:**
- A watcher cycle that raises a database error can page twice for one outage: the supervisor's component page and the heartbeat-write DB streak. This was already the case before; both now wait 30 min.
- The route reports stale after 90 s while the API watch uses 600 s. Between those ages they move the shared incident between `pending` and `closed`. That sends nothing and logs at info, but it writes the incident row about once a minute during that window.
---

### Branch `claude/alert-entry-and-blip-fix`: missing demo entry alert, short-blip worker alerts, flaky tests (state 2026-12-17)

Branched from main `ae08c06f`. Commits are local only: **not pushed, no PR**. Nothing ran against a real database, BloFin or Telegram. The Postgres tests ran on a throwaway `postgres:16-alpine` container on `127.0.0.1:5437/alphatrade_test`, set up as in `docs/ci-local.md`. The container was stopped and removed after the run.

**Code head:** `6ccbe8e1` (this handoff file is the one commit on top of it).

| Commit | What |
|---|---|
| `6b122671` | Regression test for the missing entry alert, written first: **2 failed, 1 passed** on main |
| `bd20849f` | Fix: the open page is retried until Telegram takes it |
| `b1c464f1` | Worker alert windows ≈ 10 min (config, `.env.example`, docs, tests) |
| `bbe25c68` | Flaky `'627'` assertion in `test_pnl_from_blofin.py` fixed |
| `6ccbe8e1` | Two existing tests' open-page fakes updated for the retry |

---

#### 1. Missing entry notification before the stop-out alert

**Root cause.** The governed BloFin demo has one code path that sends Telegram open and close pages: `GovernedBloFinDemoLoop.reconcile_command`, through `_queue_trade_telegram`. D-line, Nested, SFP, limit and trigger entries all fill through it. The worker submit path calls it right after the send, and `reconcile_pending` calls it every cycle.

- The open page was queued **only by the reconcile that first journaled the entry**. The check was `opened_before = _open_page_not_due(...)`, which was true as soon as a `JournalTrade` with `entry_price` existed.
- The page was held on the session, sent after commit on the single background `telegram-alert` thread, and tried **once**. Any failure was logged and dropped:
  - Telegram answered with an error or timed out: `safety_alert_telegram_failed code=demo_trade_opened`.
  - The worker process stopped (deploy, restart, RSS watchdog) between the commit and the background send.
  - Building the page raised: `demo_trade_telegram_queue_failed ... code=demo_trade_opened`.
- Every later reconcile saw the journaled entry and skipped the open page for good. The close page is queued independently when the exit is resolved, so it still went out at the stop-out. That matches 17 Dec exactly: `❌ Demo trade closed: BTC short (loss)` with no `🟢 Demo trade opened` before it.
- **Not confirmed from production logs:** which of the three failures hit the BTC short at 16:01 UTC. See follow-up 1.

Paths checked and ruled out: the demo pages are not gated by strategy (D-line is not special-cased). There is no other path that journals a demo entry first: the paper `execution_service` projection is paper-only, and the manual/Telegram-control paths are not bot demo plans. The dedup key `demo_trade_opened:<trade id>` is unique per trade. The Settings switch and allowlist apply to open and close pages the same way.

**Fix** (no migration, no new env var):
- The entry transaction now stores `open_page_due` in `audit_logs`: `resource_type=demo_trade_open_page`, the command id as `resource_id`, and the step in `redacted_metadata.operation`. This is the same pattern as `demo_limit_entry`. It is written before the page is built, so a formatting error is retried too.
- `ExitMonitorAlert` has a new optional `on_delivered` hook. The background sender calls it once Telegram has accepted the alert, or when this process had already sent it. For the open page, the hook stores `open_page_sent` in its own short transaction, and only if it is not already there.
- `_open_page_not_due` now also returns "due" when `open_page_due` exists and `open_page_sent` does not. Each reconcile of the trade queues the page again until Telegram takes it. If the stop fires first, the reconcile that resolves the exit queues the open page before the close. They go out in order, because the sender is one FIFO thread.
- **No duplicates:**
  - An in-flight send is not doubled, because the in-process dedup checks the second send after the first succeeded.
  - A restart after a successful send does not resend, because of the durable `open_page_sent`.
  - **Remaining window:** if the process dies between Telegram's answer and that one write, the page can be sent twice. This is documented in the module docstring.
- Trades journaled before this deploy have no `open_page_due`, so they are **never paged late** (no backlog burst on deploy).
- While Telegram is down, the retry makes one send attempt per reconcile per open trade. It stops when the page is delivered or the trade is finished.

**Tests** (`tests/test_demo_trade_open_page_retry.py`, Postgres): they use the production reconcile, queue, after-commit background sender and audit record. Only `TelegramAlertDeliveryProvider.deliver` is faked.
- The open page fails, then the stop fires: the open page is sent, and before the close page. This is the regression case; **red on main**.
- The open page keeps failing: it is retried on each reconcile, sent once when Telegram is back, and never again after later reconciles, a simulated restart, or the close. **Red on main.**
- The open page is delivered the first time: it is never resent, including after a restart. Passes on main too; it guards against duplicates.

Two existing tests used fakes that never "deliver", so they were updated:
- `test_governed_blofin_demo.py::test_worker_venue_fills_journal_restart_and_protection`: its spy now confirms delivery after commit.
- `test_demo_ladder_telegram.py`: its bare-session open-page tests now fake the new helpers.

#### 2. Short-blip worker / DB alerts

**Why it fired.** The API's heartbeat watch checks every 60 s and opens an incident on the first check where the `paper_worker` row is older than `DEEP_HEALTH_WORKER_MAX_AGE_SECONDS`, which was 300. There is no grace period. The paging incident ran from 16:07 to 16:10 CET, so the heartbeat row went about 5 + 3 ≈ 8 minutes without a write. Two things can cause that:
- A Render restart or deploy: the old process stops, then boot, migrations and the first cycle run.
- One slow loop: the heartbeat is written around each cycle, and "running" is re-stamped only at the start of a cycle.

I could not tell which one happened without the Render logs.

**New defaults.** All about 10 minutes, matching `PAPER_WORKER_TELEGRAM_FAILURE_PAGE_MINUTES=10`; each env var still overrides its default.

| Setting | Old | New | Why this number |
|---|---|---|---|
| `DEEP_HEALTH_WORKER_MAX_AGE_SECONDS` | 300 | **600** | 10 min without a heartbeat |
| `PAPER_WORKER_DB_FAILURE_ALERT_LOOPS` | 5 | **40** | The streak counts watcher loops at the **15 s** poll (`WATCHER_PAPER_POLL_INTERVAL_SECONDS`), not 30 s. 40 × 15 s = 10 min. The suggested 20 would be about 5 min. |
| `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS` | 3 | **4** | Failed demo reads back off 2×/4×/8×/16× the 45 s interval, so failures land at 0, 90, 270, 630 s. The 4th is about 10.5 min in. The suggested 6 would be about 35 min (2070 s). The old 3 was 4.5 min. |

These values differ from the brief (20 and 6) on purpose, to match the 10-minute window; see follow-up 2.

Files: `backend/src/app/core/config.py`, `.env.example`, `docs/outside_monitoring.md`, `backend/tests/test_outside_monitoring.py`. New tests cover:
- the default values;
- env overrides;
- an 8-minute restart gap that does not page while a 20-minute outage does;
- the DB streak: 20 failed loops (5 min) do not page, the 40th does;
- the BloFin streak against the real backoff schedule.

The existing stale-heartbeat tests now use 11 min. Before the config change these tests gave **5 failed, 25 passed**; after it, all pass.

#### 3. Flaky tests
- **`test_pnl_from_blofin.py::test_cc_trade_without_blofin_pnl_is_pending_not_price_math`: fixed.** It asserted `"627" not in result.model_dump_json()`, which failed whenever a random id or timestamp contained `627`. It now walks the JSON dump and checks that no number (string money included) is in `[627, 628)`, the 627.77244 price-math P&L. I checked that ids and timestamps containing `627` don't trip it and that `"627.77244"` and `627.1` do.
- **`frontend` `DayReview.test.tsx` ("one chart per coin"): not changed.** It passed 6 of 6 isolated runs (`13 passed` each). Reading the code shows no clear race: the chart is created once per mounted `CandleChart`, with an effect that has empty dependencies. See follow-up 3.

---

#### Commands and real outputs
Run in `backend/` with the venv from `uv sync --frozen --all-extras`, and `AT028_POSTGRES_URL=postgresql+psycopg://alphatrade:alphatrade@127.0.0.1:5437/alphatrade_test` (the throwaway container).

```
# before the fix (at 6b122671)
PYTHONPATH=src .venv/bin/pytest tests/test_demo_trade_open_page_retry.py -q
  -> FAILED ...::test_open_page_that_failed_is_sent_before_the_stop_out_close_page   (assert 0 == 1: only "✅ Demo trade closed" reached Telegram)
     FAILED ...::test_open_page_that_failed_is_retried_while_the_trade_is_open_and_sent_once   (assert 1 == 2: no retry)
     2 failed, 1 passed

# outside monitoring tests before the config change
PYTHONPATH=src .venv/bin/pytest tests/test_outside_monitoring.py -q
  -> 5 failed, 25 passed in 17.30s

# first related run after bd20849f (before the fakes were updated)
  -> 14 failed, 304 passed in 404.92s
     (12x test_worker_venue_fills_journal_restart_and_protection: assert [0, 1] == [0] -- spy never delivers, page re-queued;
      2x test_demo_ladder_telegram open-page tests: fake session/_queue signature)
PYTHONPATH=src .venv/bin/pytest tests/test_demo_ladder_telegram.py "tests/test_governed_blofin_demo.py::test_worker_venue_fills_journal_restart_and_protection" -q
  -> 48 passed in 143.22s

# final targeted run at 6ccbe8e1
PYTHONPATH=src .venv/bin/pytest tests/test_demo_trade_open_page_retry.py tests/test_demo_trade_telegram.py \
  tests/test_governed_demo_lifecycle.py tests/test_governed_blofin_demo.py tests/test_demo_ladder_telegram.py \
  tests/test_telegram_message_switches.py tests/test_sfp_forward_test.py tests/test_paper_exit_monitor.py \
  tests/test_worker_restart_alerts.py tests/test_demo_reconcile_dead_commands.py tests/test_governed_demo_limit_entry.py \
  tests/test_demo_owner_close.py tests/test_outside_monitoring.py tests/test_model_defaults_consistency.py \
  tests/test_telegram_poll_failure_alerts.py tests/test_telegram_poll_stamp.py tests/test_pnl_from_blofin.py -q
  -> 381 passed in 422.35s (0:07:02)

.venv/bin/ruff check <10 changed .py files>          -> All checks passed!
.venv/bin/ruff format --check <10 changed .py files> -> 10 files already formatted
.venv/bin/mypy src/app/services/demo_trade_telegram.py src/app/services/safety_alerts.py src/app/services/paper_exit_monitor.py src/app/core/config.py
  -> Success: no issues found in 4 source files
.venv/bin/mypy src/app/services/governed_blofin_demo.py
  -> Found 12 errors in 1 file; all on lines from older commits (git blame: 07704cd4, 2a8eecdb, 974fc934, ba818d72), none in this branch's changes

# frontend (no change), in frontend/ after npm ci
npx vitest run src/components/research/day-review/DayReview.test.tsx   (x6)
  -> Tests  13 passed (13)   each time
```
Full backend gate not run (`Full-Backend: false`).

#### Files changed
`backend/src/app/services/demo_trade_telegram.py`, `backend/src/app/services/governed_blofin_demo.py`, `backend/src/app/services/safety_alerts.py`, `backend/src/app/services/paper_exit_monitor.py`, `backend/src/app/core/config.py`, `.env.example`, `docs/outside_monitoring.md`, `backend/tests/test_demo_trade_open_page_retry.py` (new), `backend/tests/test_outside_monitoring.py`, `backend/tests/test_pnl_from_blofin.py`, `backend/tests/test_governed_blofin_demo.py`, `backend/tests/test_demo_ladder_telegram.py`.

#### Follow-ups
1. **Confirm the 17 Dec cause in the Render worker logs** around 16:01–16:05 UTC: look for `safety_alert_telegram_failed code=demo_trade_opened`, `demo_trade_telegram_queue_failed`, or a worker restart (`paper_worker` boot lines or an RSS watchdog trip) right after the BTC short's entry commit. The fix covers all three.
2. **Sofien to confirm the alert numbers:** 40 DB loops and 4 BloFin reads instead of the suggested 20 and 6. They differ because the real cadences are 15 s loops and a backing-off 45 s read. If 6 BloFin reads (~35 min) is preferred, set `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS=6` on Render.
3. **DayReview flake:** the cause is not proven. The most likely suspect is the 1 s default `findBy`/`waitFor` timeouts under full-suite parallel load. Capture the failing assertion from a CI run before changing anything.
4. Production envs that set `DEEP_HEALTH_WORKER_MAX_AGE_SECONDS`, `PAPER_WORKER_DB_FAILURE_ALERT_LOOPS` or `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS` explicitly on Render keep those values. Check the dashboard and remove the overrides if they are set.
5. The ladder TP/stop messages and the close page are still single-attempt (unchanged); only the open page is retried.
6. Before merge: run the full backend gate and get a Griller review on the final head.
