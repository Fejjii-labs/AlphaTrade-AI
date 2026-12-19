# CI exercises the real code (audit item 6)

Branch `claude/ci-exercise-code`, from `main` 1e239d35. Written after the measurement step.
The task brief asked for the work directly and forbade pushing or opening PRs, so this plan
was not reviewed as a draft PR before coding. It is the record of what was planned.

## Measured (run 50252986593, `backend-full`, 18 Dec 2026)

- Pytest step 08:03:48 to 10:03:07 UTC: 11,689 passed in 7,092 s, one process, no parallelism.
- The cost is spread out, not concentrated: the 50 slowest tests are 949 s. About 3,500 tests
  take 0.5 to 10 s each, about 5,600 s in total.
- Profile of a typical slow test (`test_research_ideas.py`): about 4 s of **setup** and 91% CPU.
  The time goes to `create_app()` (about 2.2 s here; it builds about 1,300 FastAPI routes per
  call) and bcrypt at the default cost 12 (about 0.35 s per hash and per login check).
- A random 50-file sample (872 tests, 854 s of test phases) spent at least 294 s in `create_app`
  (121 calls counted; calls bound before the counter was installed were missed) and 134 s in
  bcrypt (381 calls). Real `time.sleep` in that sample: 0 s.
- Database setup is already cheap: migrations run once per process into template databases
  (`tests/support/postgres_template.py`), and each fixture clones one.
- Late, long-lived process: `test_worker_db_retry.py` tests take 16 s each in the 2 h run and
  1 s in isolation. The time is the production `gc.collect()` in `release_allocator_memory`,
  which gets slower as one process's heap grows over 11,689 tests.

## Plan

1. bcrypt cost 4 for salts made in the pytest process (conftest only).
2. Split the suite across 8 CI jobs by whole test file, balanced by committed per-file
   durations. Each shard is one serial pytest process with its own PostgreSQL service, as
   today, so test isolation does not change. A gate job proves the shards cover the selection.
3. An automatic `postgres` marker. PR CI runs every marked test in the 8 shards, and the
   focused `backend` job gets a PostgreSQL service too. The whole suite stays on the
   `full_backend` dispatch (owner decision of 24 Nov: no trailer starts it).

Not chosen: pytest-xdist inside one runner. The fixtures rename databases per worker
(`alphatrade_test_gw0`), but several safety guards assert the exact name `alphatrade_test`,
and the guest seed and cleanup tests need a pre-migrated database per worker. Making that
work means editing those guards, which is a larger change. It could be added inside the
shards later.

Not done: making `create_app()` cheaper. That is application code, and it is still the
largest single per-test cost (follow-up).
