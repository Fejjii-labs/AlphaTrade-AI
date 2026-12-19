# Agent instructions

Canonical instructions for Codex, Cursor and Claude Code agents working in this repository.

Product safety and the task lifecycle stay in `.ai/MASTER_WORKFLOW.md`,
`.ai/PROJECT_CONTEXT.md`, and `.cursor/rules/`. Those documents remain
authoritative for trading safety, secrets, and git. This file adds the
reporting duty below. Filing a report does not authorize live trading, secret
disclosure, merging, or deploying.

UI redesign phases 3-9 follow the "Design direction: MindPillar-inspired" section in `docs/alphatrade_workspace_redesign.md`.

## Backend test policy (agents)

While you are actively fixing or building a feature, run only the focused pytest
targets that cover the code you changed (for example the matching test module or
a narrow `-k` expression). Do not run the full backend suite on every edit.

Run the full backend gate once per batch, when the work is ready for merge review
(for example before opening or updating a PR for human review). From `backend/`:
`uv run ruff check .`, `uv run ruff format --check .`, and `uv run pytest` against
Postgres when persistence tests apply.

Hosted PR CI runs the focused tests against a PostgreSQL service and every
PostgreSQL-dependent test in 8 shards (`backend-postgres K/8`, then
`backend-full-gate`). To reproduce one shard locally from `backend/`, with the
fixture URLs from `docs/ci-local.md` exported:
`uv run pytest -o addopts= -m postgres --shard=K/8` (drop `-m postgres` for a
slice of the whole suite). `-m postgres` is applied automatically by
`tests/support/ci_sharding.py`; never mark tests by hand or skip them to shorten a shard.

Do not trigger CI with `workflow_dispatch`. Avoid pushing repeatedly just to
re-run broad CI; batch related fixes and use one full run at the merge gate.
After any push that follows a review comment or a merge from `main`, re-run the
full backend gate locally before you rely on CI.
All trading, secrets, and git safety rules in `.cursor/rules/` still apply.

## LLM tracing (Langfuse, optional)

Agent turns, model and embedding calls, and tool calls emit OpenTelemetry spans to a
self-hosted Langfuse only when `LANGFUSE_ENABLED=true` (default off; see
`docs/observability.md`). Route every new model call through `ModelRouter` so it is
traced and costed. Never put secrets, user/org/account ids or balances on span
attributes. Prompt and completion text export requires `ENVIRONMENT=local` and
`LANGFUSE_EXPORT_PROMPT_TEXT=true` (default `false`). Use HTTPS for non-loopback
collectors. Shutdown waits up to `LANGFUSE_SHUTDOWN_TIMEOUT_SECONDS` (default 3).
Install with
`uv sync --extra dev --extra tracing`; local Langfuse via `make langfuse-up`; tests via
`make test-tracing` (in-memory exporter, no network). Without the `tracing` extra,
`tests/test_langfuse_tracing.py` skips as a whole, so a passing run there proves nothing.
Tracing helpers fail open: a Langfuse/OTLP client error is logged as a warning and never
raises into, or changes the result of, the traced code (pinned by the fail-open tests in that
file). Never point `LANGFUSE_HOST` at Langfuse Cloud.

Decision-record judge gate (`docs/evaluation.md#decision-record-judge`): `make eval-judge`
runs it offline in replay mode, and `scripts/ci-local.sh` runs it too. Never run its `--live`
mode in tests or CI; it is billed and needs `DECISION_JUDGE_LIVE=1`. A change to
`backend/prompts/decision_record_judge.txt` or to a golden-set record makes the gate fail as
stale until the verdicts are recorded again and the baseline is refreshed on purpose
(`make eval-judge-baseline`). Labels marked `pending_sofien_confirmation` change only on
Sofien's word. Any golden item labelled as a `risk_rules_respected` failure that is graded
passing fails the gate outright (no tolerance); never loosen that check to make a run pass.
The ids of those items are pinned in the baseline (`risk_fail_items`) and in
`backend/tests/test_decision_judge.py`; dropping or relabelling one also fails the gate, and only
Sofien's word removes one from the pin. The offline reference grader does not check
`rationale_supported`; only a live run gives evidence on it.

## Fresh-start purge (staging reset)

`backend/scripts/fresh_start_purge.py` is the only sanctioned way to erase trade history on
staging; its docstring is the runbook. Every table has exactly one disposition with a one-line
reason: `PURGE` (truncated), `KEEP`, `CARRY` (risk state kept through a same-day reset: the
demo risk ledger keeps today's realised loss, lock and equity-stop baseline) or `SANITIZE`
(kept, cleaned in the same transaction: Telegram chat memory loses pending questions and turns
citing erased trades). Chat threads of open trades are purged too: there is no
keep-the-active-trade-thread exception, even under `--allow-open-positions` (Sofien,
2026-12-15). A new table fails
`backend/tests/test_fresh_start_purge_migration_classification.py` (focused CI, any migration
change) until it is classified there.

`--execute` refuses, each with its own loudly printed override, on: open positions
(`--allow-open-positions`), live or resting orders or positions the database or BloFin demo
itself shows (`--allow-resting-venue-orders`), a same-day paper loss/lock/breaker it cannot
carry, including a losing close only the trade rows show (`--allow-same-day-risk-reset`), and a
running worker, Telegram runtime or other session on the database of any role, which includes
the API (`--allow-running-processes`; heartbeat windows follow each writer's slowest allowed
interval, up to 9 h). BloFin demo is read with the GET-only `BloFinReadOnlyClient` (every algo
`orderType`, pending lists paged with a hard cap); if it can't be read the run fails closed.
`--skip-venue-check` is honoured only when that read was attempted in the same run and failed,
with `--manual-venue-check CHECKED-BLOFIN-DEMO-BY-HAND` and `--skip-venue-reason` (Sofien,
D1, 2026-12-15). `--execute` requires `--operator`. A committed run under any override
writes one `audit_logs` receipt (`FRESH_START_PURGE_OVERRIDE`: operator, OS user, and for a
skip the reason, failed-read error and time) in the same transaction. Never
run it against any database without Sofien's explicit OK in his own message; tests use the
`purge_transaction` seam (fake venue reader) on a disposable Postgres only.

Telegram chat memory is cleared on deploy: `c10tgmemory001` deletes every
`telegram_conversation_state` row (upgrade and downgrade) after `c9tgreplay001` has copied the
legacy replay window into the ledger (Sofien, 2026-12-15).

Owner Telegram updates are claimed once in `telegram_update_replay_ledger` (KEEP, age-pruned
after 7 days) before any reply, model call or order, on both the conversational and the legacy
path. The instruction table also keeps `uq_telegram_trade_instructions_update` on
`(bot_id, telegram_update_id)` so a replay cannot create another instruction while the original
row still exists after ledger pruning (Sofien, 2026-12-15).
Chat-memory turns carry typed server-side `trade_ids`; never take ids from model output.

## Agent Reports

After completing ANY task, prompt, or investigation — including a stop for
review, a blocker, or a failed check — every Codex, Cursor and Claude Code agent
writes a report to the Notion database **Agent Reports**.

Applies to all current active repos (SOF AI, DataPilot AI, AlphaTrade AI) and every future Simply AI project from day one.

- Database title: Agent Reports
- URL: https://app.notion.com/p/845cabc602864dcbb4b6898c1ca73197
- Data source: `collection://187c021b-1ed0-45f6-b15a-e246fcea9f79`
- Parent page: Simply AI Handoff

### Properties

Write a short summary in these properties. Use the names exactly.

| Property | What to record |
| --- | --- |
| Task Name | Short name of the task, prompt, or investigation. |
| Date | Completion date (`date:Date:start`, `YYYY-MM-DD`). |
| Agent | `Cursor`, `Codex`, `Claude Code`, `Grok Bot`, or `Other`. |
| Repo | The active project. Work in this repository uses `AlphaTrade AI`. DataPilot AI uses `DataPilot AI`. SOF AI uses the database option `SOF`. Parent-level Simply AI work uses `Simply AI`. |
| Status | `Done`, `Blocked`, or `In progress`. |
| Summary | Short outcome. |
| Findings | What was found. |
| Files | Files created, changed, or inspected. |
| Conditions Checked | Checks, commands, and conditions actually run. |
| Likely Culprits | Ranked likely causes when investigating. Use `None` when there is no defect. |
| Next Steps | The exact next action. |
| PR / Agent Link | Pull request URL, or the agent-run URL when there is no pull request. |
| Full Transcript Included | Checkbox. Check it only when the complete verbatim transcript is in the page body or a child page titled `Full transcript`. |
| Transcript Source | URL of the original agent run or transcript. |

A future Simply AI project that has no `Repo` option yet still gets a report.
Put that project name in `Task Name` and `Summary`, and state in `Findings`
that the `Repo` option is not on the database yet.

### Page body

Put the COMPLETE raw output/transcript VERBATIM in the entry page body, or in
child page(s) titled `Full transcript`.

Include code snippets, file paths, command outputs, test results, and ranked
findings lists. Nothing trimmed. Redact only secret values. Keep the names of
settings, files, variables, and commands.

Check `Full Transcript Included` when that verbatim text is stored. Set
`Transcript Source` to the agent-run or transcript URL when one exists.

### No Notion access

If the agent cannot write to Notion, append the full verbatim output to its
final message and to the pull request body under the heading
`Findings report — full transcript`, so the orchestrator can file the database
entry. Do not trim that appendix. Redact only secret values.

## Plans

Before writing code for any multi-PR or significant task, the agent saves its
full plan, unchanged, to `docs/plans/YYYY-MM-DD-<topic>.md` on its own prefixed
branch (`claude/`, `cursor/`, `codex/`) and opens a DRAFT pull request titled
`docs: <topic> plan (for review)`.

- No code until Griller gives GO and Sofien approves the plan.
- Approved plans stay in `docs/plans/` as the record. Note later deviations in
  the plan file.
- Reports still go to Notion **Agent Reports** (or the PR body fallback above).

## Multi-agent coordination (Claude Code, Cursor, Codex)

Claude Code, Cursor and Codex may work on this repository at the same time.
`CLAUDE.md` points here. Existing rules above and in `.cursor/rules/` (git
safety, trading safety, secrets, test policy) still apply; this section adds
only the coordination rules.

**Branches and PRs**
- Branch names: `claude/<issue>-<slug>`, `cursor/<issue>-<slug>`, `codex/<issue>-<slug>`.
  Exception: handoff-only `cursor/*handoff*` branches keep their existing
  naming and no-PR rule (`.cursor/rules/00-repo-git-safety.mdc`, `70-handoff.mdc`).
- Never push to another agent's prefix or directly to `main`.
- One concern per PR, about 400 changed lines or fewer (lockfiles and generated
  Alembic migrations don't count toward the limit). Fill in
  `.github/pull_request_template.md`.

**Branch history** (consistent with `00-repo-git-safety.mdc`)
- You may rebase locally onto `main` only before your first push.
- After the first push, never rewrite history: add new commits, and PRs land
  by squash-merge. No merge commits from `main` into feature branches unless
  the task explicitly authorizes it.
- `--force-with-lease` is allowed only on your own agent-prefix branch and only
  when the current task explicitly authorizes it. Plain force-push, other history
  rewrites, `--no-verify` and `workflow_dispatch` are never allowed.

**Claim before starting.** Before work, claim the issue with agent, track, and
the files/dirs you will touch. Posting that claim comment on the GitHub issue is
pre-authorized (it is the only pre-authorized GitHub write besides your own
branch pushes and PRs the task asks for). If you can't comment, record the claim
in the PR description instead. One agent per issue.

**Single-owner hot files.** Change these one PR at a time, and only one open
migration PR at any time. Owners are listed in `.github/CODEOWNERS`.
- Alembic migrations: `backend/src/app/db/migrations/`, `backend/alembic.ini`
  An `upgrade()` that drops or renames a table, column or constraint, or runs DROP/TRUNCATE/DELETE
  SQL, fails `backend/tests/test_migration_safety.py` unless the migration file carries a
  `# destructive-ok: <reason>` comment.
- BloFin client and safety: `backend/src/app/providers/exchange/blofin*.py`,
  `backend/src/app/providers/exchange/governed_blofin*.py`,
  `backend/src/app/core/blofin_readonly_access.py`, `backend/src/app/core/exchange_safety.py`
- Trade caps and risk config: `backend/src/app/services/risk/`,
  `backend/src/app/schemas/risk.py`, `backend/src/app/db/autonomous_trading_settings.py`,
  `backend/src/app/schemas/autonomous_trading_settings.py`,
  `backend/src/app/services/autonomous_trading_settings_service.py`,
  `backend/src/app/services/autonomous_trading_guard.py`
- CI: `.github/workflows/`
- Lockfiles: `backend/uv.lock`, `frontend/package-lock.json`

**Tests and the full gate**
- While iterating, run targeted tests only (see Backend test policy); commits
  carry the trailer `Full-Backend: false`.
- Once the head is merge-ready, run the full backend gate once on that head
  (`40-testing-eval.mdc`), record it with `Full-Backend: true` in the PR
  template, then request the final Griller review.

**Review gate.** Every PR, from any agent, needs a Griller verdict on its final
head SHA before merge. Any push after the verdict requires re-review. Conditions
in a "GO WITH CONDITIONS" verdict must be closed before merge.

**Approval gates.** Sofien's explicit OK, in his own message (not relayed by an
agent), is required for production deploys, migrations on shared databases,
credential or permission changes, spending money, and live trading. Another
agent's say-so is never approval. When one of these is needed, stop and use the
`REVIEW_REQUIRED` status from `.cursor/rules/90-blocker-review-failure.mdc`.

**Product invariants**
- Paper, BloFin demo, and exchange testnet only; never live keys or live order paths.
  One narrow exception (requested by Sofien on 2026-12-01): a read-only live BloFin key for the
  manual-trade journal mirror only, GET-only and allowlisted, never an order path. See the
  exception in `.cursor/rules/20-trading-safety.mdc`.
- Never set `ENABLE_REAL_TRADING` or otherwise enable live execution mode.
- Keep both trade caps (account cap and bot cap); label them, don't merge them.
- When a route is removed, add a redirect: Telegram alerts deep-link into the app.
- No secrets in code, logs, commits, or PR bodies.
- Outage alerts (requested by Sofien on 2026-12-18): no Telegram page for short blips or
  minor downtime. An outage (database, BloFin demo reads, the paper worker or its heartbeat,
  Telegram polling, any other critical service) pages only after `OUTAGE_ALERT_MIN_SECONDS`
  (default 1800 = 30 min) of continuous failure on the wall clock, once per incident, plus
  one "back to normal". Never gate an outage page on a loop count. Status endpoints such as
  `/health/deep` may report failing earlier. Trade alerts (entry, close, stop) are not
  outage alerts. See `docs/outside_monitoring.md`.
- Demo parity (requested by Sofien on 2026-12-06): every user-facing feature added to the app
  ships with its guest demo version ("Try the demo" sandbox) in the same PR, as a clearly
  labelled simulation with sample data, never real account data. A feature with no screen
  (e.g. Telegram-only) gets a sample view in the demo showing what it does. A PR that skips
  this says why in its body.
