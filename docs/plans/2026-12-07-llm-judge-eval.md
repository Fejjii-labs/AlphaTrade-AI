# LLM judge for stored trade decision records (plan)

Branch `claude/llm-judge-eval`. Implementation was requested directly by the coordinator in the
task prompt; Griller GO and Sofien's approval of this plan are not recorded here (open question
in `HANDOFF_PR.md`).

## Goal

Grade stored trade decision records (assessment / candidate / eligibility-risk / plan fields)
against a three-criterion rubric with a judge model, and gate regressions locally against a
committed baseline, offline and deterministic by default.

## Steps

1. `Settings.judge_model` (`JUDGE_MODEL`, default `gpt-6.1-sol`, the Tier A default) in
   `core/config.py` and `.env.example`; covered by `test_model_defaults_consistency.py`.
2. Versioned prompt `backend/prompts/decision_record_judge.txt`; manifest entry in
   `tests/fixtures/prompt_manifest.json`.
3. `app/decision_judge/judge.py`: pydantic `DecisionRecord`, `JudgeOutput` (per-criterion
   score 1-5, pass/fail, rationale), `JudgeVerdict` (overall score derived in code),
   `parse_judge_output`, `DecisionJudge` routed through `ModelRouter` (fail closed, so the
   router records `system_prompt_sha256`, `prompt_id`, `prompt_version`).
4. `app/decision_judge/gate.py`: golden-set schema, replay cache, metrics (overall mean,
   per-criterion agreement with expected labels), baseline comparison with tolerances.
5. Golden set `evaluation/datasets/decision_golden_set.json` from real repo material only, each
   item with its source path and a proposed label `pending_sofien_confirmation`;
   `evaluation/golden_set_review.md` for confirmation.
6. Replay cache `evaluation/datasets/decision_judge_replay.json` and baseline
   `evaluation/baselines/decision_judge_baseline.json`. No live judge call was made (no paid
   calls in this task), so the committed replay entries come from a deterministic offline
   reference grader and are labelled as such; `--live --record` replaces them with model output.
7. CLI `evaluation/evaluate_decision_judge.py` (replay default, `--live` opt-in),
   `make eval-judge`, step in `scripts/ci-local.sh`. No hosted workflow change.
8. Tests `backend/tests/test_decision_judge.py`; docs in `docs/evaluation.md`.

## Deviations

- 2026-12-09: step 5 said "from real repo material only". One constructed item was added,
  `paper-loop-btc-2026-01-15-no-stop-variant` (`source.material: constructed_variant`): the paper
  candidate with its stop loss removed, so `risk_rules_respected` has an expected-fail case (no
  recorded source shows one). The offline reference grader gained a matching no-stop rule
  (`offline-reference-grader/v2`) and the baseline was refreshed to 21 items. Label pending Sofien.
- 2026-12-14 (Griller round 1 on #679, blocker B1): the gate could not fail a lenient judge, because
  one flipped expected-fail item stayed inside the 0.10 agreement tolerance. `gate.missed_risk_failures`
  now fails the gate when any item labelled as a `risk_rules_respected` failure is graded passing
  (no tolerance). Six more constructed items were added (oversized position, leverage over the cap,
  fill during a kill switch, no stop on the SFP spotter alert, two prompt-injection cases). The
  reference grader gained matching rules (`offline-reference-grader/v3`; the 21 earlier verdicts are
  unchanged) and the baseline was refreshed to 27 items. All labels pending Sofien.
