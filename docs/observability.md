# Monitoring and audit

Use this guide to observe an authorized environment without confusing configured flags, health, durable authority and actual outcomes. It reflects source at main `b58beda`, October 7, 2026. No runtime probes or metric scrapes ran for this documentation task.

## Signals and their limits

| Surface | What it reports | What it does not establish |
| --- | --- | --- |
| `GET /health` | Liveness, build and safety/evidence metadata. | Dependency readiness, fresh setup success or a fill. |
| `GET /health/ready` | Provider/dependency readiness under the current policy. | Every workflow's operational acceptance. |
| `GET /providers/status` | Registered provider health and mock/degraded/fallback observations; public status. | The resolved model or retrieval mode of every Agent turn. |
| Authenticated `GET /watcher/paper-runtime/status` | Persisted/runtime Watcher monitoring state. | An enabled flag alone does not prove a successful evaluation. |
| Authenticated `GET /watcher/watchlist/status` | Scope/slot status, configuration revision and freshness-bound observations. | A new Candidate or successful execution for every slot. |
| Authenticated `GET /audit/events` | Scoped typed security/workflow events and request filters. | A complete production security audit or immutable authority for every log message. |
| Usage/model-call observations | Provider, model/cost/fallback information where recorded. | Billing-grade cost when labeled estimated; instrumentation coverage for every path. |
| `GET /metrics` when explicitly enabled | Low-cardinality RED HTTP metrics. | A deployed Prometheus/APM service or full distributed tracing. |

Sources: [health routes](../backend/src/app/api/routes/health.py), [provider routes](../backend/src/app/api/routes/providers.py), [Watcher routes](../backend/src/app/api/routes/watcher_paper.py), [audit routes](../backend/src/app/api/routes/audit.py), [metrics](../backend/src/app/observability/metrics.py).

## Logs and worker health

Structlog supports `LOG_JSON=true` and `LOG_LEVEL=INFO`. Request middleware binds request/trace IDs and returns request correlation metadata. Redaction covers known token/key/password patterns, but evidence collection still needs sanitization before sharing. Do not print environment values, connection URLs with credentials, raw prompts, private accounts or sensitive audit records.

The [paper worker supervisor](../backend/src/app/workers/paper_worker.py) maintains separate Watcher/Telegram heartbeats, errors, restart/cycle counts and authority-drift checks. Process/memory diagnostics are recorded by the relevant runtime modules. A healthy process can still report stale evidence, no setup or a refused action; those meanings should remain distinct.

`METRICS_ENABLED=false` is the default. Outside local, the metrics route requires a configured scrape token. HTTP RED metrics use method/route/status-class labels, not user IDs, symbols, prompts or raw query strings. The LangSmith settings (`LANGSMITH_API_KEY`) were never wired and have been removed; a leftover environment variable is ignored. LLM tracing is the optional, self-hosted Langfuse integration below. Complete distributed OpenTelemetry/APM acceptance is not established here.

## LLM tracing (self-hosted Langfuse, optional)

[`app/observability/tracing.py`](../backend/src/app/observability/tracing.py) can export OpenTelemetry spans for agent turns, model calls and tool calls to a **self-hosted** Langfuse over OTLP/HTTP (`<LANGFUSE_HOST>/api/public/otel/v1/traces`, HTTP Basic auth with the project public/secret key). It is off by default. Use a host you operate. Settings rejects `langfuse.com` and its subdomains, and the exporter ignores environment HTTP proxies and refuses redirects.

### Flags

| Setting | Default | Meaning |
| --- | --- | --- |
| `LANGFUSE_ENABLED` | `false` | Install the tracer at process start (API, workers, Telegram activation). |
| `LANGFUSE_HOST` | `http://localhost:3100` | Base URL of the self-hosted Langfuse web service. HTTP is restricted to loopback and all other hosts require HTTPS. URLs with userinfo are refused. |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | empty | Project keys from the local Langfuse. Both are required when enabled; `repr=False`. |
| `LANGFUSE_EXPORT_PROMPT_TEXT` | `false` | Only `ENVIRONMENT=local` can opt in to exporting redacted prompts and completions. Spans carry prompt provenance by default. Tool payloads, embedding text, voice audio, and voice transcripts are excluded. |
| `LANGFUSE_SHUTDOWN_TIMEOUT_SECONDS` | `3.0` | Maximum wait for the background exporter to flush on process exit. Pending spans can be dropped after the deadline. |

Install the optional exporter with `uv sync --extra tracing`. The `dev` extra includes the OpenTelemetry SDK and the OTLP/HTTP exporter, so the tracing tests (in-memory or mocked transport, no network) run in the full backend gate. The production Docker image requires a build with the tracing extra to export spans. With the flag off, AlphaTrade skips tracer initialization and trace payload construction. With the flag on and the extra missing, the process logs `langfuse_tracing_unavailable` and runs untraced. LangGraph can import OpenTelemetry independently when it is installed.

### Run it locally

1. `cp deploy/langfuse/.env.example deploy/langfuse/.env` and replace **every** `CHANGEME` before the first start (see "Secrets before first start" below).
2. `make langfuse-up` (wraps `docker compose -f deploy/langfuse/docker-compose.langfuse.yml --env-file deploy/langfuse/.env up -d`). The stack is Langfuse web + worker, Postgres, ClickHouse, Redis and MinIO in its own compose project; only `127.0.0.1:3100` (UI/API) and `127.0.0.1:9190` (MinIO media) are published.
3. Open `http://localhost:3100`, create a user, organization, project and API keys (or preset them with the `LANGFUSE_INIT_*` variables).
4. In the backend `.env`: `LANGFUSE_ENABLED=true`, `LANGFUSE_HOST=http://localhost:3100`, `LANGFUSE_PUBLIC_KEY=...`, `LANGFUSE_SECRET_KEY=...`; then `cd backend && uv sync --extra dev --extra tracing` and start the API.
5. `make langfuse-down` stops it; the named volumes keep the data.

#### Secrets before first start

Every `CHANGEME` value in `deploy/langfuse/.env` must be replaced before the first `make langfuse-up`. The compose file's built-in fallbacks are public upstream sample values and must not be relied on.

- `SALT`, `ENCRYPTION_KEY` and `NEXTAUTH_SECRET`: generate each one separately with `openssl rand -hex 32`. `ENCRYPTION_KEY` must be exactly 64 hex characters. If it is left as `CHANGEME`, `http://localhost:3100` answers HTTP 500.
- `LANGFUSE_PG_PASSWORD`, `CLICKHOUSE_PASSWORD`, `MINIO_ROOT_PASSWORD` and `REDIS_AUTH`: set them before the first `make langfuse-up`. The named volumes (`langfuse_postgres_data`, `langfuse_clickhouse_data`, `langfuse_minio_data`, `langfuse_redis_data`) keep the values they were initialized with. Postgres, for example, ignores a changed password on an existing volume. To change them later, run `make langfuse-down`, delete the `langfuse_*` volumes (this wipes local traces), and start again.
- `deploy/langfuse/.env` is gitignored. Never commit it or reuse its values elsewhere.

The compose file uses the Langfuse 4 web and worker images. End-to-end ingestion and rendering in the Langfuse UI are not established. [Upstream Docker Compose](https://github.com/langfuse/langfuse/blob/main/docker-compose.yml)

### What is captured

| Span | Parent | Attributes |
| --- | --- | --- |
| `agent.turn` (`agent`) | — | intent, message class, safety verdict, risk level of the LangGraph turn. |
| `agent.node.<name>` | `agent.turn` | Node name; error status if the node raises. |
| `model_task <purpose>` (`chain`) | current span or new trace | Purpose, prompt id/version, selected tier/model, resolved model, attempt count, `fallback_used`, `unavailable`, failure category, total tokens, total cost and cost source, total latency. |
| `llm <purpose>` (`generation`) | `model_task` | One per provider attempt, timed from the `ModelCallAttempt` record. Includes provider, requested/resolved model, input/output/cached/reasoning tokens, estimated cost from existing usage telemetry, latency, tier, fallback policy and outcome, failure category, prompt id/version and `system_prompt_sha256`. Failed attempts carry `error.type` and level `ERROR`. If an exception was raised, its type is recorded as an event. |
| `tool <name>` (`tool`) | current span | Tool name, success, `used_fallback`, latency, and level `ERROR` on failure. |

Interactive, Telegram, and capture paths add spans around their turn or capture entry points. Model calls for replies, memory, document suggestions, capture, research drafts, routed narrative, and trade-instruction fallback use `ModelRouter`. A model task starts its own trace when there is no agent span. The candidate alert gateway builds deterministic alerts.

Provider probes, the legacy direct narrative path, and OpenAI embeddings have their own spans. Voice session spans have child observations for Realtime responses, GPT Live sessions, and reasoning delegation. Realtime records usage from provider receipts. GPT Live records billed seconds and estimated cost from the final receipt.

### What is redacted

Every span is scrubbed in a wrapping exporter immediately before export, whatever set the attribute:

- The structlog redaction patterns from `app/guardrails/redaction.py` (API keys, bearer/basic tokens, passwords, passphrases, connection strings, PEM keys, emails, phone numbers, Telegram bot tokens), applied to every string attribute, event attribute and status message.
- Attribute keys that look like credentials (the same key test the logs use) are replaced by `***REDACTED***`.
- Trace-only patterns cover unlabeled OpenAI and Anthropic keys, GitHub and Slack tokens, JWTs, AWS secret-shaped strings, and long hex strings. The exporter preserves the explicit system prompt SHA-256 provenance attribute. These patterns run on export copies of spans.
- Private account data: keys and `key=value`/`"key": value` text for account ids, sub-accounts, UIDs, wallet ids, balances, equity, available, margin, PnL, position size and notional; plus any standalone 9-20 digit integer (exchange UIDs).
- User, organization and account UUIDs are not put on spans. Strings are capped at 4,000 characters.

### Limits

- Redaction is pattern-based. A secret or account value written in free text with no recognisable key or format can still pass when prompt text export is on; keep `LANGFUSE_EXPORT_PROMPT_TEXT=false` outside local debugging.
- The 9-20 digit rule also masks long integers such as millisecond timestamps in exported text.
- Voice latency is the observation duration. Realtime timing starts when the provider emits `response.created`. GPT Live usage is session-wide. Individual SDK retries within an attempt share that attempt's span.
- Spans export in a background batch. Tracing failures log warnings and allow the wrapped operation to complete with its original result or exception.
- Agent node spans rely on LangGraph carrying context into its executor; the unit test confirms this for the synchronous `invoke` path only.
- Attribute names and JSON usage and cost fields follow the Langfuse v4 mapping. [Langfuse OpenTelemetry mapping](https://langfuse.com/integrations/native/opentelemetry)

## Follow a bounded event

Record evidence date and exact service SHA first. Follow the canonical assessment/evidence hash, Candidate, eligibility/risk decision, immutable plan authorization, execution receipt/fill and Journal lineage. Use internal references in the secured operational record; publish only sanitized conclusions.

Telegram queue/admission/preview state is different from successful transport receipt. Internal paper execution is different from BloFin demo acknowledgment, protection and identity-checked fills. Existing demo exposure is not closed merely because the kill switch prevents new risk.

For PR209/SFP, follow the [bounded recovery procedure](sfp_candle_finalization_recovery.md): correct v2 policy/receipt clocks, preserved v1 rows and fresh evaluation acceptance. A `no_setup`/warm-up result can be legitimate; do not treat repeated contract errors as successful acceptance.

The October 7 package includes supplied API/worker verification on `b58beda`, applied migration `a6manualdemo001`, received Watcher notification, historical internal-paper/Journal record and successful BloFin demo account sync. [Current status](current_status.md) separates those reports from independently checked GitHub metadata. Native demo order acceptance, fresh SFP recovery and existing Journal repair remain pending.

## Operational references

[Deployment](deployment.md) · [source contracts](market_source_contracts.md) · [worker stability](runtime_stability_ci_memory_001.md) · [backup/restore runbook](backup_restore_runbook.md) · [evaluation](evaluation.md).

Earlier smoke/drill/handoff results apply to their stated date, environment and commit. Repeated status pages or a green CI badge do not establish new operational evidence.
