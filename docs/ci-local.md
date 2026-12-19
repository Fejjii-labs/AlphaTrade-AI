# Local CI

Run the development gate from the repository root on Intel macOS or Linux with
Git, Bash, uv, Python 3.12, and Node.js 24 with npm. Keep the local
`origin/main` ref current. No GitHub Actions run is needed for this gate.

```sh
git fetch origin main
make ci
# Equivalent on a machine without make:
bash scripts/ci-local.sh
```

The gate installs locked dependencies, checks backend Ruff lint and formatting,
and runs focused pytest targets. The selector compares the working tree
(including untracked source and tests) with the merge base of HEAD and
`origin/main`. The gate also runs frontend lint, typecheck, unit tests, API
contract drift detection, and a production build. Use a development checkout
without deployment environment settings.

Test selection: a changed `backend/src/app/` file selects `tests/test_<file stem>*.py`.
For the agent, router, retrieval, guardrail, voice and capture code
(`AGENT_SOURCE_PATHS` in `scripts/run_backend_focused.py`) it also selects every test
that imports the file, or an agent module that imports it, found by reading the
tests' imports; no test list is kept by hand. A change under `backend/prompts/` selects
the prompt registry, prompt hash and version-manifest tests. A prompt edit needs a
`# version` bump and a matching entry in `backend/tests/fixtures/prompt_manifest.json`
(the failing test prints the entry to paste).

## Optional pre-push hook

```sh
bash scripts/install-hooks.sh
```

The hook runs the same gate before pushing the checked-out commit. Commit or
stash tracked and untracked changes before pushing. The installer preserves
existing hook setups and tells you when to integrate the gate manually.
Disable the hook installed by this script with
`git config --local --unset core.hooksPath`.

## Full backend gate

The full suite was 11,689 tests and took 1 h 58 min as one process on the hosted
runner (run 50252986593, 18 Dec 2026). It needs a disposable PostgreSQL 16 server on loopback with a
superuser role `alphatrade`/`alphatrade` (the suite drops and recreates
schemas) and a database named `alphatrade_test`. Some tests assert that exact
name, so the script refuses any other database.

With Docker:

```sh
docker run --detach --rm --name alphatrade-ci-postgres \
  -p 127.0.0.1:5433:5432 \
  -e POSTGRES_USER=alphatrade -e POSTGRES_PASSWORD=alphatrade \
  -e POSTGRES_DB=alphatrade_test postgres:16-alpine

# Run this check before the suite. Retry it if Postgres is still starting.
docker exec alphatrade-ci-postgres pg_isready -U alphatrade -d alphatrade_test
```

With a local PostgreSQL 16 instead (Linux package or Homebrew), as a superuser:

```sh
psql -d postgres -c "CREATE ROLE alphatrade LOGIN SUPERUSER PASSWORD 'alphatrade'"
psql -d postgres -c "CREATE DATABASE alphatrade_test OWNER alphatrade ENCODING 'UTF8' TEMPLATE template0"
```

The database must be UTF-8. A cluster created with the `C`/`POSIX` locale
defaults to `SQL_ASCII`, and psycopg then cannot connect (`TypeError: cannot
use a string pattern on a bytes-like object`).

Then point every fixture URL at it (use port 5432 for a local server) and run
the gate:

```sh
ci_postgres_url=postgresql+psycopg://alphatrade:alphatrade@127.0.0.1:5433/alphatrade_test
export AT028_POSTGRES_URL="$ci_postgres_url"
export EXPERIMENT_TEST_POSTGRES_URL="$ci_postgres_url"
export BLOFIN_ACTIVITY_TEST_POSTGRES_URL="$ci_postgres_url"
export PR237_ROLLBACK_POSTGRES_URL="$ci_postgres_url"
make ci-full
# Equivalent without make: bash scripts/ci-local.sh --full
```

The full target replaces focused pytest with the full backend suite and also
runs the other local checks. The focused target skips PostgreSQL fixtures unless
the URLs above are set.

To run what hosted CI runs, use the same shard options (from `backend/`, with the
URLs above exported and a migrated `alphatrade_test_guest` database as in the
workflow):

```sh
# Every PostgreSQL-dependent test, split like the PR job (shard 3 of 8):
uv run pytest -o addopts= -m postgres --shard=3/8 --shard-report=shard-report.json
# One eighth of the whole suite, like a full_backend dispatch:
uv run pytest -o addopts= --shard=3/8
```

`-m postgres` is applied automatically (`tests/support/ci_sharding.py`): a test is
marked when its module, a `tests.*` helper it imports, or a fixture it uses mentions
PostgreSQL. Shards split whole files using `tests/support/test_durations.json`; a
stale file only unbalances them. Run shards in parallel only with one PostgreSQL
server each (see "One run per database" below).

Guards in `--full`:

- **Clean HEAD.** The evidence certifies HEAD, so the gate refuses to start with
  uncommitted or untracked changes and writes no evidence if HEAD or the tree
  changes while it runs.
- **Fixture URLs.** A PostgreSQL fixture whose URL is unset skips instead of
  failing, so a forgotten variable would look green. The gate fails when more
  tests are skipped than `CI_FULL_SKIP_BASELINE` (default 1, the count measured on
  this branch on 24 Nov). The log lists skipped tests (`-rs`), so a swapped
  skip can be spotted.
  The check is `scripts/ci-skip-guard.sh`. The hosted run is sharded, so
  `scripts/ci-shard-gate.py` applies the same rule and baseline to the skips
  summed over every shard.
- **Mypy.** `uv run mypy` runs first, on the safety modules that pass strict
  mypy today (`[tool.mypy] files` in `backend/pyproject.toml`; it also runs in
  the focused target). Add a module to that list when it is clean. Not yet clean:
  `core/exchange_readiness.py`, `providers/exchange/blofin_market_data.py` and
  `services/autonomous_trading_settings_service.py`.
- **Decision judge gate.** After mypy, both targets run
  `evaluation/evaluate_decision_judge.py` in replay mode (also `make eval-judge`):
  offline, no provider call, fails on a regression against
  `evaluation/baselines/decision_judge_baseline.json`, a stale replay entry, a pinned
  risk-fail item dropped or relabelled, or malformed input.
  See [evaluation](evaluation.md#decision-record-judge).
- **One run per database.** Each test's fixture truncates tables and ends other
  sessions on the database. A second run on the same `alphatrade_test` fails
  with `psycopg.errors.AdminShutdown` setup errors. The gate refuses to start
  while another session is connected (`CI_LOCAL_ALLOW_SHARED_DB=1` overrides).
  To run two gates at once, give each its own PostgreSQL server.
- **Shallow clones.** `tests/test_pr237_migration_aware_rollback.py` archives
  three historical commits. The gate fetches any that are missing and stops if
  it cannot.

Dependencies come from `uv sync --locked --extra dev`, the only extra the
backend defines. If your network needs the system certificate store, set
`UV_SYSTEM_CERTS=1` (`UV_NATIVE_TLS` is deprecated).

### Coverage (opt-in)

Coverage is off by default. `CI_COVERAGE=1 make ci-full` runs the suite under
`coverage run --source=app` and prints the report, saved to
`.ci-local/backend-coverage.txt`. `coverage` is fetched for that run only
(`uv run --with`), so the lockfile and dev extras do not change. It is a figure
to read, not a gate. The focused target never measures coverage.

### Evidence in the PR body

The pytest output is saved to `.ci-local/backend-full.log`. A marker is written
only when every step passed. `make ci-evidence` prints the block to paste into
the PR body: head SHA, command and the pass/fail/skip summary. It refuses when
the last passing run was on another commit.

The `Full-Backend: true` commit trailer records that this local full gate
passed on that commit. It does not start any hosted job.

## Hosted CI

The workflow runs on PR activity and manual dispatch. Jobs use their
relevant paths so an unrelated PR can still receive the existing check
contexts. A push to a branch with an open PR can still trigger a PR synchronize
run.

Every run that selects the backend (a non-draft PR touching `backend/`, the
workflows, `Makefile` or `scripts/ci-local.sh`, or any dispatch) exercises
PostgreSQL:

- `backend` has a PostgreSQL 16 service. The focused tests run against it with
  `CI=true`, so a PostgreSQL fixture without a URL fails instead of skipping.
- `backend-full` is a matrix of 8 shards, each with its own PostgreSQL service.
  On a PR it runs every PostgreSQL-dependent test (`-m postgres`, about 4,200
  tests; it shows as `backend-postgres K/8`). On a dispatch with `full_backend` it
  runs the whole suite (`backend-full K/8`). Shard 1 also runs Ruff and mypy.
- `backend-full-gate` is the one result to read: it fails unless all 8 shard
  reports exist, their selections add up to the collected count, nothing failed,
  and the summed skips stay within `CI_FULL_SKIP_BASELINE`.

A commit trailer never starts the full suite; only the `full_backend` dispatch
input does. No job needs a secret or reaches the network beyond loopback
(`pytest-socket` blocks it), and no LLM judge runs in CI.

After a full run, refresh the shard balance with
`python3 scripts/ci-test-durations.py <each shard's full-backend-junit.xml> >
backend/tests/support/test_durations.json`.

Hosted PR and manual runs can consume included Actions minutes. A zero-dollar
Actions budget with usage stopped at the limit is an organization billing
setting. Verify it separately from the workflow changes.
[GitHub Actions billing controls](https://docs.github.com/en/billing/how-tos/set-up-budgets)

### Chromium smoke investigation

`e2e-smoke` is manual-only and non-blocking. Select `e2e_smoke` in the CI
dispatch form. On failure the job uploads available Playwright traces. The
November 22 run reproduced the following errors on retry. Most locator
assertions reached the 15-second assertion limit, and the missing recovery
control consumed the 90-second test limit.
[GitHub Actions run 45061062117](https://github.com/Fejjii-labs/AlphaTrade-AI/actions/runs/45061062117) and [run 45046645840](https://github.com/Fejjii-labs/AlphaTrade-AI/actions/runs/45046645840).

| Failing Chromium spec | Cases and observed cause |
| --- | --- |
| `e2e/blofin-repair.spec.ts:42` | 1280px and 390px. Both expect `Stored identities and history`, renamed to `Stored evidence and history`. |
| `e2e/dashboard-demo-account.spec.ts:7` | 1280px and 390px. The fixture supplies a fresh snapshot. The dashboard now reuses it until due, so the expected immediate refresh never occurs. |
| `e2e/deep-link-contracts.spec.ts:20` | Invalid Journal entry case. The test expects the former `journal-stale-entry` test ID. |
| `e2e/manual-demo-recovery.spec.ts:130` | Recovery after reload. Click waits for the same missing `Stored identities and history` label. |
| `e2e/native-activity.spec.ts:83,107,119` | Drill-down at 320px, actual Journal, and account change. The tests target the previous Journal surface. TradesScreen replaced it and renders BloFin sync and fills separately. |
| `e2e/notification-settings-v2.spec.ts:145` | 390px and 320px. The old watchlist-error text is absent. |
| `e2e/simplified-ui-smoke.spec.ts:27` | Desktop/mobile navigation and preview. The exact level-one `Autonomous Trading` heading is absent. |
| `e2e/smoke.spec.ts:11,136` | API happy path returned zero journal knowledge chunks. Public UI expected a missing `real trading disabled` text badge. |
| `e2e/workspace-redesign.spec.ts:376` | 1280px found five primary links and expected seven. At 390px the actual route was `/knowledge?tab=knowledge` and the spec expected `/agent?tab=documents`. |

The navigation counts, redirects, and missing copy show stale UI assertions.
The slim UI changed the Journal, navigation, alerts and autonomous pages.
Subsequent UI polish renamed the recovery summary, and the performance change
altered refresh scheduling. The knowledge search returned HTTP success with an
empty chunk list after the test saw a ready index. The logs do not establish
why the search returned no match. Chromium started successfully in both runs.
[Slim UI](https://github.com/Fejjii-labs/AlphaTrade-AI/commit/5391d0ba),
[UI polish](https://github.com/Fejjii-labs/AlphaTrade-AI/commit/b5b1b3b7),
[dashboard scheduling](https://github.com/Fejjii-labs/AlphaTrade-AI/commit/1ceaa816).
