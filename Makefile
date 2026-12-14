.PHONY: ci ci-full ci-evidence langfuse-up langfuse-down test-tracing eval-judge eval-judge-baseline

LANGFUSE_COMPOSE = docker compose -f deploy/langfuse/docker-compose.langfuse.yml --env-file deploy/langfuse/.env

ci:
	bash scripts/ci-local.sh

ci-full:
	bash scripts/ci-local.sh --full

ci-evidence:
	bash scripts/ci-evidence.sh

# Optional self-hosted Langfuse for local LLM tracing (docs/observability.md).
# Needs deploy/langfuse/.env (copy deploy/langfuse/.env.example, replace CHANGEME).
langfuse-up:
	$(LANGFUSE_COMPOSE) up -d

langfuse-down:
	$(LANGFUSE_COMPOSE) down

# Tracing unit tests: in-memory exporter, no network.
test-tracing:
	cd backend && uv run --extra dev --extra tracing pytest tests/test_langfuse_tracing.py

# Decision-record judge regression gate: replay mode, offline, no provider calls.
eval-judge:
	cd backend && uv run --no-sync python ../evaluation/evaluate_decision_judge.py

# Deliberate baseline refresh after confirmed labels or a judge prompt bump; commit the result.
eval-judge-baseline:
	cd backend && uv run --no-sync python ../evaluation/evaluate_decision_judge.py --update-baseline
