.PHONY: ci ci-full ci-evidence eval-judge eval-judge-baseline

ci:
	bash scripts/ci-local.sh

ci-full:
	bash scripts/ci-local.sh --full

ci-evidence:
	bash scripts/ci-evidence.sh

# Decision-record judge regression gate: replay mode, offline, no provider calls.
eval-judge:
	cd backend && uv run --no-sync python ../evaluation/evaluate_decision_judge.py

# Deliberate baseline refresh after confirmed labels or a judge prompt bump; commit the result.
eval-judge-baseline:
	cd backend && uv run --no-sync python ../evaluation/evaluate_decision_judge.py --update-baseline
