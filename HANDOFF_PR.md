## Handoff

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
