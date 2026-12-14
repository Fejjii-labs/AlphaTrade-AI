## Handoff

Codex continued the interrupted Langfuse tracing track on `claude/langfuse-tracing`. The coordinator owns the push, draft PR, and review. The backend full gate is pending merge review.

### What changed

- `backend/src/app/observability/tracing.py` initializes an optional OpenTelemetry provider and sends scrubbed batches to self-hosted Langfuse over OTLP/HTTP. The default preserves prompt provenance and withholds prompt and completion text. Account identifiers and credentials are scrubbed before export. Tool payloads, embedding text, and voice audio and transcripts stay out of traces.
- `agents/graph.py`, `interactive_agent/turn_runtime.py`, and `telegram_conversation/router.py` trace turns, nodes, capture, and Telegram intent handling. `services/model_router.py` traces logical model tasks and provider attempts using existing usage, cost, and fallback records. `tools/registry.py` traces registry calls. The candidate-alert gateway renders deterministic alerts.
- `providers/llm.py`, `providers/embeddings.py`, and `services/narrative_service.py` cover the remaining direct provider probe, embedding, and legacy narrative paths. `agent_voice/` and `api/routes/agent_voice.py` trace both voice routes and reuse existing usage receipts. The voice execution-import boundary test still passes.
- `main.py`, the worker and Telegram entry points, and the capture evaluator configure tracing from Settings. Config and env examples retire the unused LangSmith key. `backend/pyproject.toml`, `backend/uv.lock`, and `Makefile` add the optional dependencies and local commands.
- `docs/observability.md`, `AGENTS.md`, and `deploy/langfuse/` cover configuration, local setup, and limitations. `CLAUDE.md` already delegates to the canonical `AGENTS.md`. This backend-only observability change has no user-facing surface or guest demo variation.

### Enable locally

1. Copy `deploy/langfuse/.env.example` to `deploy/langfuse/.env` and fill in the local placeholders. Run `make langfuse-up` and create a project in the local UI at `http://localhost:3100`.
2. Set `LANGFUSE_ENABLED=true`, `LANGFUSE_HOST=http://localhost:3100`, and the local project key variables in the backend environment. Leave `LANGFUSE_EXPORT_PROMPT_TEXT=false` for provenance-only tracing.
3. From `backend/`, run `uv sync --extra dev --extra tracing` and restart the API or worker. From the root, run `make test-tracing` for in-memory validation and `make langfuse-down` to stop the stack.

### Validation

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

### Known gaps and next steps

- Starting the Langfuse stack and rendering a trace in its UI are not established. Docker Compose was unavailable on this host. The first end-to-end check should use the separate local stack with tracing enabled and mock providers.
- Pattern redaction can miss unlabeled arbitrary private text. Leave prompt text export off unless performing controlled local debugging. SDK-internal retries share an attempt span, and GPT Live receipts report session-wide duration and cost.
- Before requesting merge review, the coordinator should run the full backend gate on the review head, check the local Langfuse UI, and submit the head for Griller review.

### Update 2026-12-09 (Claude Code)

Done:
- **Langfuse secrets before first start** (`docs/observability.md` "Secrets before first start", `deploy/langfuse/.env.example` header, compose header comment): every `CHANGEME` must be replaced before the first `make langfuse-up`. `SALT`, `ENCRYPTION_KEY` (exactly 64 hex chars) and `NEXTAUTH_SECRET` each come from `openssl rand -hex 32`. A `CHANGEME` `ENCRYPTION_KEY` makes `http://localhost:3100` answer HTTP 500. `LANGFUSE_PG_PASSWORD`, `CLICKHOUSE_PASSWORD`, `MINIO_ROOT_PASSWORD` and `REDIS_AUTH` must be set before the first start, because the named `langfuse_*` volumes keep their initial values. Changing them later means `make langfuse-down` and deleting those volumes, which wipes local traces.
- **Merged `origin/main`** into the branch (no conflicts) and ran the full backend gate on the merged head. Results are in the "Update 2026-12-13" section below.

Still open:
- **Langfuse UI trace check:** start the local stack, enable tracing with mock providers, and confirm a trace renders at `http://localhost:3100`. Not established; this host has no Docker.
- **Griller review** on the final head SHA.
- **Merge OK** from Sofien.
- `HANDOFF.md` / `CHANGELOG_SESSION.md` (70-handoff) were not regenerated in this run, and the Notion Agent Reports entry was not filed (no Notion access).

### Update 2026-12-14 (Codex, PR #682 Griller round 1)

Fetched and merged `origin/main` at `32f3935045ae9f469cd1a6c36245bac321378e89`.
The merge was conflict-free. Commit and verification are local.

- E1. Span start, attribute conversion and writes, error marking, end, and export failures log warnings without changing application control flow. The tool regression injects a failure after execution and checks the tool ran once and returned its result. Voice generation uses the same guarded span end.
- E2–E3. Plaintext OTLP is limited to `localhost`, `127.0.0.0/8`, and `::1`. All other collectors require HTTPS. Prompt and completion text export requires `ENVIRONMENT=local`. Tracing and text export default off.
- E4. Explicit shutdown and process exit wait up to `LANGFUSE_SHUTDOWN_TIMEOUT_SECONDS` (default 3 seconds) for queued spans. Both paths were tested with a loopback collector that accepts connections and never replies.
- E5–E6. Shared log and trace redaction covers the additional credential formats and bytes. Prompt SHA-256 provenance is retained. Tests verify that URL userinfo is refused, exception messages stay out of exported spans, and OTLP redirect and error response bodies are blanked.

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

### Update 2026-12-14 (Codex, PR #682 full-backend regression)

CI run `49196069889` on `eb0beee7` reported 307 failures and 158 errors.
The E5 value-only hex pattern replaced receipt and plan hashes in metadata
that `AuditService` persists. Manual demo history then compared the redacted
receipt facts against the original integrity hash and rejected them. The same
pattern replaced a long activity direction label before the API could cap it.

Structured audit and business metadata now preserve unlabeled hex, JWT-shaped
values, and strings shaped like AWS secret keys. Credential-like field names
still trigger redaction. Log and trace output explicitly opt into E5
value-only matching. The regression test covers a 64-hex receipt hash, a
hexadecimal native account UID, and labeled credentials.

Validation commands run from `backend/`:

```bash
TZ=UTC uv run --offline --no-sync pytest -v --tb=short \
  tests/test_guardrails.py tests/test_langfuse_tracing.py tests/test_config.py \
  tests/test_config_jwt.py tests/test_model_defaults_consistency.py \
  tests/test_logging_exc_info.py tests/test_uvicorn_access_log_redaction.py

fixture_url=postgresql+psycopg://alphatrade@127.0.0.1:55428/alphatrade_test
TZ=UTC PGOPTIONS='-c timezone=UTC' AT028_POSTGRES_URL="$fixture_url" \
  EXPERIMENT_TEST_POSTGRES_URL="$fixture_url" \
  uv run --offline --no-sync pytest -vv -rs --tb=short \
  tests/test_manual_demo_lifecycle_workflow.py tests/test_manual_demo_reconciliation.py \
  tests/test_manual_blofin_demo.py tests/test_stale_demo_entry_reconciliation.py \
  tests/test_blofin_presentation_evidence.py tests/test_experiment_native_identity.py \
  tests/test_autonomous_activity.py::test_long_labels_are_capped

uv run --offline --no-sync ruff check src/app/guardrails/redaction.py \
  src/app/core/logging.py src/app/observability/tracing.py tests/test_guardrails.py
uv run --offline --no-sync ruff format --check src/app/guardrails/redaction.py \
  src/app/core/logging.py src/app/observability/tracing.py tests/test_guardrails.py
```

The redaction, tracing, configuration, and logging run passed all 284 tests.
The PostgreSQL rerun used a disposable PostgreSQL 16.2 instance on loopback.
On the initial run, the server inherited `Africa/Tunis`, which changed ISO
timestamp offsets in fill hashes, and the experiment fixture URL was unset
(171 passed, 16 failed, 5 skipped). The rerun set UTC for PostgreSQL sessions
and configured both fixture URLs.

The UTC PostgreSQL rerun passed all 192 tests. There were no failures or skips.

| Test file or selection | Passed |
| --- | ---: |
| `test_manual_demo_lifecycle_workflow.py` | 42 |
| `test_manual_demo_reconciliation.py` | 49 |
| `test_manual_blofin_demo.py` | 62 |
| `test_stale_demo_entry_reconciliation.py` | 23 |
| `test_blofin_presentation_evidence.py` | 10 |
| `test_experiment_native_identity.py` | 5 |
| `test_autonomous_activity.py::test_long_labels_are_capped` | 1 |

Ruff lint and format, the staged diff check, and Gitleaks passed. This is a
local follow-up commit. The full backend gate and final-head review remain
pending.
