## Handoff

Branch `claude/llm-judge-eval`, based on `origin/main` `d8b3cfbf`. Commits are local and have not been pushed.

### What changed

- **Judge** (`backend/src/app/decision_judge/judge.py`): grades one stored trade decision record (`DecisionRecord`: kind, symbol, timeframe, direction, state, stored rationale, cited market data, risk parameters/verdict, confidence) on three criteria:
  - `rationale_supported`: the cited market data supports the stored rationale.
  - `risk_rules_respected`: the risk rules were respected.
  - `confidence_justified`: the stated confidence is justified.

  The structured output (`JudgeOutput`, strict JSON schema) gives each criterion a score from 1 to 5, pass/fail and a short rationale. A criterion passes exactly when its score is 3 or higher; a reply that breaks this is rejected. The overall score is the mean of the three, computed in code.

  The call goes through `ModelRouter`. Both tiers resolve to `Settings.judge_model`, the router is fail-closed, and each attempt records `prompt_id`, `prompt_version` and `system_prompt_sha256`.
- **Config**: `JUDGE_MODEL` / `Settings.judge_model`, default `gpt-6.1-sol` (the same as the Tier A default). It is set in `.env.example`, covered by `test_model_defaults_consistency.py`, and listed in `CLAUDE.md`'s canonical model list.
- **Prompt**: `backend/prompts/decision_record_judge.txt` v1 (rubric). It has entries in `tests/fixtures/prompt_manifest.json`, `test_prompt_version_manifest.py` and `test_prompt_registry.py`.
- **Golden set**: `evaluation/datasets/decision_golden_set.json` has **20** items, all from repository material, each with a source path and pointer:
  - 1 recorded closed-loop paper candidate (`docs/evidence/full_paper_closed_loop_acceptance_001.json`). It is a deterministic fixture run (`httpx.MockTransport`), so its prices are fixture values.
  - 13 BTC SFP backtest losses: round 1 gallery joined with round 3's VWAP/F1–F3 verdicts.
  - 5 BTC SFP backtest wins from round 1.
  - 1 illustrative alert from `docs/sfp_spotter.md`.

  No market data was invented. I checked the doc figures arithmetically: stops are on the losing side and at least 0.7% from entry, and all 13 F1–F3 verdicts match the cited VWAPs. Labels are proposed with `label_status: pending_sofien_confirmation`, and `evaluation/golden_set_review.md` is the table to confirm them.
- **Gate** (`backend/src/app/decision_judge/gate.py`, `evaluation/evaluate_decision_judge.py`): runs in replay mode by default, offline and deterministic. It fails in these cases:
  - the overall mean drops more than 0.25 below `evaluation/baselines/decision_judge_baseline.json`;
  - any criterion's label agreement drops more than 0.10 below the baseline;
  - the golden-set size changes;
  - a replay entry is missing or stale.

  Replay entries are bound to their record's SHA-256 and, for model verdicts, to the prompt version and hash. `--live` is opt-in: it needs `DECISION_JUDGE_LIVE=1` and `--max-items`, and it refuses the mock provider.
- **Local CI**: `make eval-judge`, `make eval-judge-baseline`, and a replay step in `scripts/ci-local.sh`, which the `.githooks/pre-push` hook runs. `.github/workflows/` is untouched.
- **Docs and rules**: a "Decision-record judge" section in `docs/evaluation.md`; a bullet in `docs/ci-local.md`; the agent rule in `AGENTS.md`; the script added to `.cursor/rules/40-testing-eval.mdc`; the plan record in `docs/plans/2026-12-07-llm-judge-eval.md`.

### Files

New:
- `backend/src/app/decision_judge/{__init__,judge,gate}.py`
- `backend/prompts/decision_record_judge.txt`
- `backend/tests/test_decision_judge.py`
- `evaluation/evaluate_decision_judge.py`
- `evaluation/datasets/decision_golden_set.json`
- `evaluation/datasets/decision_judge_replay.json`
- `evaluation/baselines/decision_judge_baseline.json`
- `evaluation/golden_set_review.md`
- `docs/plans/2026-12-07-llm-judge-eval.md`
- `HANDOFF_PR.md`

Changed:
- `backend/src/app/core/config.py`
- `.env.example`
- `backend/tests/test_model_defaults_consistency.py`
- `backend/tests/test_prompt_version_manifest.py`
- `backend/tests/test_prompt_registry.py`
- `backend/tests/fixtures/prompt_manifest.json`
- `Makefile`
- `scripts/ci-local.sh`
- `docs/evaluation.md`
- `docs/ci-local.md`
- `AGENTS.md`
- `CLAUDE.md`
- `.cursor/rules/40-testing-eval.mdc`

### How to enable / run

From the repo root:

```sh
make eval-judge             # replay gate, offline
make eval-judge-baseline    # deliberate baseline refresh; commit the result
```

From `backend/`:

```sh
uv run python ../evaluation/evaluate_decision_judge.py --reference --record    # regenerate reference verdicts, offline
DECISION_JUDGE_LIVE=1 uv run python ../evaluation/evaluate_decision_judge.py --live --max-items 20 --record    # billed; Sofien's call
```

Nothing is enabled at runtime. The judge is only called by the CLI's `--live` mode.

### Tests run (exact commands, results)

From `backend/`, at HEAD before this handoff commit:

- `uv run --no-sync pytest -o addopts= -p no:cacheprovider -q tests/test_backend_ci_scope.py tests/test_config.py tests/test_config_jwt.py tests/test_decision_judge.py tests/test_deployment_safety.py tests/test_model_call_prompt_hash.py tests/test_model_defaults_consistency.py tests/test_prompt_registry.py tests/test_prompt_version_manifest.py` → **200 passed**. This is the exact focused selection `scripts/run_backend_focused.py --list-only` gives for this branch.
- `uv run --no-sync pytest -o addopts= -p no:cacheprovider tests/test_decision_judge.py tests/test_prompt_version_manifest.py tests/test_model_defaults_consistency.py tests/test_config.py tests/test_ci_skip_guard.py tests/test_live_market_activation.py tests/test_docker_compose.py tests/test_phase2_model_router.py` → **164 passed**. This run came before the `test_prompt_registry.py` fix.
- `uv run --no-sync ruff check . ../scripts/run_backend_focused.py` → all checks passed.
- `uv run --no-sync ruff format --check . ../scripts/run_backend_focused.py` → 1865 files already formatted.
- `uv run --no-sync mypy` → no issues in 76 source files.
- `uv run --no-sync mypy --strict src/app/decision_judge` → no issues.
- `uv run --no-sync python ../evaluation/evaluate_decision_judge.py` → `Decision judge gate (replay): PASS`. The baseline is overall mean 3.1 with agreement 0.70 / 1.00 / 0.95.
- The deliberately regressed replay fails in tests: `test_gate_fails_on_a_regressed_replay` and `test_cli_replay_exit_codes` (exit 1).

Not run:
- the full backend gate (`make ci-full`, PostgreSQL);
- the frontend;
- `make ci` end to end (it runs `npm ci` and a frontend build).

`Full-Backend: false` on every commit.

### Known gaps

- **The committed replay verdicts are not model output.** No live judge call was made (no paid calls in this task). They come from the offline reference grader: crude rules, provenance `reference`. The baseline therefore measures that grader, not the judge model, so the judge's real quality is **not established**.
- **There is no expected-fail item for `risk_rules_respected`.** No real record in the repo shows a risk violation or an acted-on BLOCK, so agreement on that criterion cannot catch a judge that passes everything. The fail paths are covered by unit tests only.
- **No source stores a confidence for SFP trades.** All 18 have `confidence: null`, and C is proposed as fail for them. The SFP rationale text is assembled from quoted rule definitions and the table columns, not from free text stored at decision time.
- **3 of the 20 items are not real market decisions.** 1 is a fixture run and 1 is an illustrative doc example; both are labelled as such in `source.material` and `source.note`.
- **Live-mode telemetry is not persisted.** The CLI runs without a database session, so `ModelCallAttempt` rows are not written. Prompt id, version and SHA are kept in the replay entry provenance instead.
- **The diff is over the ~400-line PR guideline.** It is about 750 lines of code plus 398 lines of tests, plus data. The commits split cleanly into judge core, gate plus data, and CI plus docs if a split is wanted.
- **No demo-parity view.** There is no user-facing feature or screen; this is an offline eval tool.
- **Some handoff and report steps were not done:**
  - `HANDOFF.md` / `CHANGELOG_SESSION.md` (70-handoff) were not regenerated; the coordinator asked for this file instead.
  - The Notion Agent Reports entry was not filed (no Notion access); the coordinator should file it from this handoff.
  - Griller GO and Sofien's plan approval (AGENTS.md "Plans") are not recorded; implementation was directed by the coordinator.

### Next steps

1. Sofien confirms or corrects the labels in `evaluation/golden_set_review.md`, then `make eval-judge-baseline`.
2. With Sofien's OK for the spend, run `--live --max-items 20 --record` once, refresh the baseline and commit both. After that, the gate checks real judge verdicts.
3. Add real records with risk violations, BLOCK verdicts and stored confidence, for example exported eligibility/candidate rows from staging with Sofien's approval.
4. Run the full backend gate once at merge-ready, then get a Griller review.
