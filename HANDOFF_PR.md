## Handoff

### Branch `claude/telegram-poll-stamp`: `telegram_poll_ok` never written in production (state 2026-12-17)

Branched from main `4a9698cf` (includes #721). Commits are local only: **not pushed, no PR**. Nothing ran against a real database, BloFin or Telegram.

**Code head:** `069c9bfe` (this handoff file is the one commit on top of it).

| Commit | What |
|---|---|
| `6c1f742f` | Regression test written first. It fails on main: 2 failed / 5 passed. |
| `069c9bfe` | Fix. |

#### Root cause

The worker wrote `telegram_poll_ok` in `telegram_cycle` only after `TelegramPaperRuntime.run_cycle()` returned, by reading `runtime.last_poll_ok_at`. So a getUpdates that answered was dropped whenever a later step of the same cycle raised. An inbound-lane poll, which runs on its own thread, was recorded only if a later cycle finished. The production signal that looked healthy hid this. The `telegram` row's fresh heartbeat and lease owner come from `try_acquire_runtime_lease`, which runs at the start of every cycle before any poll, so they don't show that a cycle finishes. `activation_state`/`inbound_mode` keep whatever the last finished publish wrote.

Other hypotheses checked and ruled out by reading the code and running probes:
- **Wrong poller:** every getUpdates goes through this runtime (lane, projection pass, enrollment pass).
- **Boot cleanup:** it keeps the stamp when `TELEGRAM_INBOUND_MODE=polling`.
- **Wrong component name:** it matches.
- **Throttle or session factory:** behave the same as for `blofin_demo_ok`.
- **Other row deleters:** nothing else deletes `controlled_runtime_status` rows.

When `run_cycle` returns normally, the old code does stamp, which I verified with a probe. **Not confirmed from production:** which later step raises there. See follow-up 1.

#### Fix
- `TelegramPaperRuntime.on_poll_ok`: an optional hook called right after each getUpdates that answered (`_poll_answered()`), on whichever thread polled: the inbound lane, the projection pass or the enrollment pass. A hook error is logged as `telegram_poll_ok_hook_failed` with the error class only. A failing poll raises before the hook, so it stamps nothing. Message processing is unchanged.
- `paper_worker._build_armed_supervisor` sets `telegram_runtime.on_poll_ok = SuccessStamp(TELEGRAM_POLL_OK_COMPONENT, factory=factory).mark`, and `telegram_cycle` now only maps the cycle outcome.
- `SuccessStamp.mark` is now lock-protected, because the lane thread calls it.
- No migration, no new env var, no change to `/health/deep` logic.

**Files changed:** `backend/src/app/telegram_activation/runtime.py`, `backend/src/app/workers/paper_worker.py`, `backend/src/app/services/outside_monitoring.py`, `backend/tests/test_telegram_poll_stamp.py` (new).

**Test (`tests/test_telegram_poll_stamp.py`):** it uses the production path: `build_paper_worker_supervisor` with armed staging Telegram settings, driving a real `TelegramPaperRuntime` in projection posture. It runs each case with the inbound lane (`TELEGRAM_TRADE_INSTRUCTIONS_ENABLED` + `TELEGRAM_LONG_POLL_SECONDS`) and without it. Only the activation controller is faked. The database is SQLite in memory.
- An empty poll that answered is stamped even when a later step of the cycle fails. This is the regression case, red before the fix.
- A successful empty poll stamps, and a failing poll does not.
- Boot cleanup keeps `telegram_poll_ok` when polling runs, and still drops `blofin_demo_ok` when the demo sync is off.

#### Commands and results (run in `backend/`, venv via `uv sync --frozen --all-extras`)
```
# before the fix (at 6c1f742f)
PYTHONPATH=src .venv/bin/pytest tests/test_telegram_poll_stamp.py -q
  -> 2 failed, 5 passed  (both ...even_if_the_cycle_then_fails[inbound_lane|cycle_poll]: assert None is not None)

# after the fix (at 069c9bfe)
PYTHONPATH=src .venv/bin/pytest tests/test_outside_monitoring.py tests/test_telegram_poll_stamp.py
  -> 32 passed in 20.86s
PYTHONPATH=src .venv/bin/pytest tests/test_paper_worker_supervisor.py tests/test_telegram_trade_instructions_routing.py tests/test_telegram_order_freshness.py tests/test_telegram_enrollment_intake.py
  -> 112 passed, 2 skipped (Postgres-only) in 29.61s
.venv/bin/ruff check  <4 changed files>        -> All checks passed!
.venv/bin/ruff format --check <4 changed files> -> 4 files already formatted
.venv/bin/mypy src/app/telegram_activation/runtime.py src/app/services/outside_monitoring.py src/app/workers/paper_worker.py
  -> Success: no issues found in 3 source files
.venv/bin/mypy (same) + tests/test_telegram_poll_stamp.py
  -> 101 errors, all in tests/test_disarmed_render_worker_boot.py (an existing file that mypy follows through the import); 0 in changed files
```
Full backend gate not run (`Full-Backend: false`).

#### Follow-ups
1. **Confirm in production logs** after deploy: `telegram_poll_ok` should appear within about 1 min and `/health/deep` should show `telegram_poll: ok`. Also search the worker logs for `paper_worker_component_failed component=telegram` and `telegram_inbound_lane_error`. If Telegram cycles do fail after their poll, that is a separate bug, and this fix makes the stamp independent of it. If instead the lane logs show getUpdates failing (e.g. a 409 conflict), the stamp is correctly absent: Telegram polling itself is down.
2. **`/health/deep` reports `disabled` when the stamp row is absent and the API env lacks `TELEGRAM_INBOUND_MODE=polling`.** So a worker whose polls have *never* succeeded since the row was cleared is invisible. Suggested fix: also treat the check as enabled when the worker's own fresh `telegram` row says `inbound_mode=polling` (and is not paused or disarmed), or set the flag on the API service.
3. A poll whose updates raise during processing (not rate limiting) is not stamped. A poison update that is re-fetched every time would read as a stale poll, which is arguably correct. Worth a decision.
4. While the kill switch is on, the runtime does not poll, so `telegram_poll` goes stale (503) after `DEEP_HEALTH_TELEGRAM_MAX_AGE_SECONDS`. That was already true; decide whether that is wanted.
