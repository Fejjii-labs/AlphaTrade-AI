## Handoff

Branch `claude/judge-followups`, based on `main` `1d034ee7` (the merged LLM judge, #679). Committed locally only, **not pushed**, no PR opened.
It closes Griller's non-blocking conditions C1-C3 from the #679 round-2 review (`/workspace/griller/alphatrade-pr679-round2-2026-12-14.md`).
It also makes the gate CLI report malformed input as a FAIL line instead of a traceback. No labels changed, no live or paid calls, and nothing in trading or risk code was touched (`app/services/risk/` and the other hot files are untouched).

### What changed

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

### Note on Griller's J10

I reproduced Griller's exact J10 mutant (`fail_closed=True` -> `False` in `judge.py`, from `muts679r2b.json`). On `1d034ee7`, before this branch's changes, the existing `test_judge_router_is_fail_closed_with_no_deterministic_stand_in` already **fails** under it, at `assert result.unavailable is True`. Deleting the argument fails it the same way. I could not reproduce the "SURVIVED" result. A likely cause is that Griller's mutant run used a test selection that left this test out, but that is not confirmed. The new constructor-level test pins the argument anyway.

### Files

- `backend/src/app/decision_judge/gate.py`
- `evaluation/evaluate_decision_judge.py`
- `evaluation/baselines/decision_judge_baseline.json` (adds `risk_fail_items`; metrics unchanged)
- `backend/tests/test_decision_judge.py`
- `docs/evaluation.md`, `docs/ci-local.md`, `evaluation/golden_set_review.md`
- `AGENTS.md` (judge-gate paragraph); `CLAUDE.md` unchanged (it defers to `AGENTS.md`; nothing in it conflicts)
- `HANDOFF_PR.md`

### Checks run (targeted only, `Full-Backend: false`)

From `backend/`:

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

### Not done / next

- Full backend gate not run (targeted only, as the task asked). Run it once on the merge-ready head and record `Full-Backend: true`.
- Griller re-review on the final head is required before merge. C4 (cap the live run, read verdicts before recording) and Sofien's confirmation of the labels (at least the 7 K-fail and 2 injection items) are still open. They belong to the paid-run step, not to this PR.
- Agent Reports (Notion): this session had no Notion access. The report is in the final message for the orchestrator to file.
- Demo parity: not applicable (no user-facing feature).
