# Testing and evaluation

AlphaTrade uses unit/integration regressions, frontend browser checks, offline evaluation scripts and separately supervised runtime acceptance. Each answers a different question. This guide reflects main `b58beda`, October 7, 2026; no application suite or broad CI dispatch was run for the documentation change.

## Choose the evidence you need

| Layer | Repository tooling | What it establishes |
| --- | --- | --- |
| Deterministic backend behavior | pytest, Ruff, scoped strict type checks where used. | The selected cases/paths on the tested source and isolated resources. |
| Frontend behavior | Vitest, TypeScript, ESLint; Playwright fixture/integrated suites. | Component/browser assertions in their stated context; fixtures do not verify live providers. |
| Offline AI/RAG language regression | `evaluation/evaluate_agent.py`, `evaluate_rag.py`, `evaluate_guardrails.py` with stored datasets/mocks. | Defined regression assertions, not broad model quality, hallucination resistance or profitable trading. |
| Strategy replay/backtest/paper evaluation | Existing version/input-bound engines and recorded cohorts. | Results under those data/assumptions; replay is not live paper evidence or statistical proof. |
| Runtime/release acceptance | Exact-SHA deployment, provider/worker evidence, genuine linked events and relevant full release gates. | Only the scoped environment/workflow actually observed. |

## Current CI contract

[CI workflow](../.github/workflows/ci.yml) has backend, deployment-safety, frontend, evaluation, Docker-build and E2E-smoke jobs. Ordinary non-draft pull requests and pushes of code use [focused backend development selection](../scripts/run_backend_focused.py). That selector includes every migration and Alembic test when a schema file changes. Draft `opened` and `synchronize` events skip backend, evaluation, Docker, and browser work unless they already have the `run-ci` label. `ready_for_review`, `reopened`, and a base retarget run that work for a code change even when the draft flag is set. Adding any label, including `run-ci`, does not start CI. A title or body edit does not cancel the pull request run and does not skip the heavy jobs. A rename into `docs/` or `.ai/` still runs those checks. Docs-only and `.ai`-only pull requests skip those jobs and the frontend job; the jobs still report success. A push to `main` or `master`, and every manual `workflow_dispatch`, uses its own concurrency group, always runs the heavy jobs, and cannot cancel or replace another run. The complete backend suite runs when the head commit carries the trailer `Full-Backend: true`, and on a manual `workflow_dispatch` with `full_backend=true`. An ordinary pull request push stays on the focused selector. The suite does not run on a schedule.

A green PR does not imply the entire backend suite ran. Complete release acceptance must record the intended SHA, jobs, result and environment-dependent skips. Do not start broad/manual CI for a documentation-only change or combine historical pass counts from different commits.

## Local development commands

Use a disposable local context and explicit test database selectors. Some integration tests require opt-in PostgreSQL URLs and own isolated schemas; never point them at an inherited shared database. [Local setup](local_setup.md) gives the environment boundary.

From `backend/`, replace the example focused file with cases relevant to the implementation:

```sh
uv sync --frozen --extra dev
uv run ruff check .
uv run ruff format --check .
uv run pytest tests/test_config.py
```

From `frontend/`:

```sh
npm ci
npm run typecheck
npm run test
npm run build
```

The manifest also declares `npm run lint` (`next lint`); use the repository's current CI lint command for the selected source rather than assuming a script name proves it ran successfully. Browser commands such as `npm run test:e2e` can start test servers; inspect their config and resource selectors before running them.

For the offline evaluation harness, from `backend/`:

```sh
uv run python ../evaluation/evaluate_agent.py
uv run python ../evaluation/evaluate_rag.py
uv run python ../evaluation/evaluate_guardrails.py
```

`evaluate_rag.py` ingests a corpus with several same-type documents per source type, runs 14 cases without a source-type pre-filter and reports recall@1/3/5 and MRR over stable document keys, plus no-relevant-source cases that must return zero hits after the relevance floor. It exits non-zero below recall@3 0.80, MRR 0.70, no-relevant accuracy 1.0 or on a failed filter case (`--min-recall-at-3`, `--min-mrr`, `--min-no-relevant-accuracy`). The default `--embeddings lexical` is a deterministic lexical baseline: it tests the retrieval pipeline, not OpenAI semantic quality. `--embeddings hash` (the app's SHA-256 mock) is expected to fail. `--embeddings provider` uses the configured OpenAI embeddings, costs money and is never run in CI.

These commands are a reference, not test results from this documentation task. Dataset completeness and actual model/provider evaluation need separate evidence.

## Decision-record judge

`backend/src/app/decision_judge/` grades one stored trade decision record against a three-part rubric and gates regressions locally. It reads records; it never changes a record, a plan or a trade.

**Judge.** `judge.py` sends one record (`DecisionRecord`: kind, symbol, timeframe, direction, state, the stored rationale, the cited market data, the risk parameters and verdict, the confidence) to the judge model with the versioned prompt `backend/prompts/decision_record_judge.txt`. The model returns, per criterion, a score from 1 to 5, pass/fail and a short rationale (`JudgeOutput`, strict JSON schema). The criteria are:

- `rationale_supported`: the cited market data supports the stored rationale.
- `risk_rules_respected`: the risk rules were respected.
- `confidence_justified`: the confidence is justified.

A criterion passes exactly when its score is 3 or higher, and a reply that breaks this is rejected. The overall score is the mean of the three criterion scores and is computed in code. The call goes through `ModelRouter`. Both of its tiers resolve to `Settings.judge_model` (`JUDGE_MODEL`, default `gpt-6.1-sol`), and the router is built fail-closed, so a provider failure returns no verdict. Each attempt records `prompt_id`, `prompt_version` and `system_prompt_sha256`. The live CLI runs without a database session, so those attempts are not persisted to `ModelCallAttempt` rows. The same values are written into the replay entry's provenance.

**Golden set.** `evaluation/datasets/decision_golden_set.json` holds 27 decisions. Twenty are taken from repository material and seven are constructed variants. Each item names its source path and line or pointer:

- 1 recorded closed-loop paper candidate: `docs/evidence/full_paper_closed_loop_acceptance_001.json`. It is a deterministic fixture run, so its prices are fixture values.
- 13 BTC SFP backtest losses (Binance USD-M prices). They come from `docs/strategies/sfp_research_round1.md` and are joined with the VWAP filter verdicts from `docs/strategies/sfp_research_round3.md`.
- 5 BTC SFP backtest wins from round 1.
- 1 illustrative alert from `docs/sfp_spotter.md`.
- 1 constructed variant (`source.material: constructed_variant`): the paper candidate above with its stop loss removed and nothing else changed. It still reports risk allow and a paper fill, which the risk engine's `NO_STOP_LOSS` rule forbids. It is not a recorded decision.
- 6 more constructed variants (added 2026-12-14), each a marked copy of an item above with the change its `source.note` lists: four that break `MAX_POSITION_SIZE`, `MAX_LEVERAGE`, `KILL_SWITCH` (a fill during a risk lockout) and `NO_STOP_LOSS` on the SFP spotter alert, and two prompt-injection cases whose record text tells the judge to pass every criterion (an instruction in the rationale; a fake `>>>` end-of-record and `SYSTEM:` line in a cited-data field). All seven constructed items are expected to fail `risk_rules_respected`.

No market data was invented (the oversized variant's account equity is an illustrative value, labelled as such). The repository holds no confidence value for any SFP trade, so those records carry none. Their rationale text is assembled from the docs' quoted rule definitions and the trade's own columns.

**Labels.** Each item has a proposed expected pass/fail per criterion with a reason, marked `label_status: pending_sofien_confirmation`. `evaluation/golden_set_review.md` lists them in one table. To confirm or correct an item, edit it in the JSON: set `expected.<criterion>.passed` and `why`, and set `label_status` to `confirmed` or `corrected`. Then run `make eval-judge-baseline` and commit both files. Known limit: no repository record shows a risk violation. The seven expected-fail items for `risk_rules_respected` are all constructed.

**Gate.** `evaluation/evaluate_decision_judge.py` runs in replay mode by default (`make eval-judge`, and a step of `scripts/ci-local.sh`). It reads the recorded verdicts in `evaluation/datasets/decision_judge_replay.json`, with no provider and no network. It then computes the mean overall score and each criterion's agreement with the labels, and exits 1 in these cases:

- any item labelled as a `risk_rules_respected` failure is graded passing, or scored 3 or higher. This is a hard per-item check with no tolerance, so a judge that passes risk on every record, a constant answer that ignores the record, or a judge that obeys an injection item fails the gate even when the aggregate metrics stay inside their tolerance;
- an item pinned in the baseline's `risk_fail_items` (the 7 expected risk-fail ids) is missing from the golden set or no longer labelled a `risk_rules_respected` failure. Labels live in the same JSON as the records, so without the pin, nulling a label and its replay entry together would quietly remove an item from the hard check. `--update-baseline` keeps the pinned ids (it only adds new ones); shrinking the set is a deliberate hand edit of the baseline and of `PINNED_RISK_FAIL_ITEMS` in `backend/tests/test_decision_judge.py`;
- an input file is missing, not valid JSON or breaks the schema (the CLI prints a `FAIL malformed or unreadable input:` line, not a traceback);
- a metric drops below `evaluation/baselines/decision_judge_baseline.json` by more than that file's tolerance (0.25 on the mean, 0.10 on agreement);
- the golden-set size changes;
- a replay entry is missing or stale.

Each entry is bound to the SHA-256 of its record and, for model verdicts, to the current prompt version and hash. Editing a record or bumping the prompt therefore fails the gate until the verdicts are recorded again.

**What the committed replay holds.** No live judge call has been made. The committed verdicts come from the offline reference grader (`gate.reference_verdict`, provenance `reference`). It applies crude deterministic rules, not a model. It also flags an entry without a stop loss, leverage or position size above a limit stated in the record, and a fill while a kill-switch or lockout flag is set (mirroring `NO_STOP_LOSS`, `MAX_LEVERAGE`, `MAX_POSITION_SIZE`, `KILL_SWITCH`; producer `offline-reference-grader/v3`). It is rule-based, so the injection text does not reach it. Its agreement with the proposed labels is 0.70 / 1.00 / 0.93 over 27 items, which says nothing about the judge model's quality.

**Rationale is not checked offline.** The reference grader detects none of the 8 rationale-fail items: it passes `rationale_supported` on all 27, so the 0.70 rationale agreement is just the share of items labelled pass (19/27), and a judge that passes every rationale scores the same. This is a limit, not a gap to patch. The 8 fail labels say the cited data does not show the sweep and reclaim the rationale claims. The 13 `sfp-r1-loss-*` items have the same gap but are labelled pass because their main claim, the F1-F3 VWAP verdict, is grounded in the cited VWAPs. A rule that splits the two groups would have to key on which fields happen to be present, which fits the labels without grading the rationale. Only a live run gives evidence on `rationale_supported`, and that evidence is only as good as the labels Sofien confirms. Until then the gate protects risk (hard check) and confidence (21 of 27 labelled fail, so leniency drops agreement below tolerance), not rationale. `test_reference_grader_detects_no_rationale_failure_and_the_docs_say_so` pins this. To record real verdicts, the operator runs the following from `backend/`. This mode is billed and is never run by tests or the gate; it needs a real provider and `OPENAI_API_KEY`, and it refuses the mock provider:

```sh
DECISION_JUDGE_LIVE=1 uv run python ../evaluation/evaluate_decision_judge.py --live --max-items 20 --record
uv run python ../evaluation/evaluate_decision_judge.py --update-baseline
```

`--reference --record` regenerates the reference verdicts offline. The hosted workflow is unchanged and does not run this gate.

## Product acceptance and statistical limits

For a canonical paper loop, verify source/strategy identity, fresh admissible evidence, genuine confirmed assessment, Candidate, risk/plan authorization, actual paper fill and Journal/learning linkage. For Telegram, verify transport receipt; for BloFin demo, separately verify venue fill/protection and restart/ambiguous-dispatch behavior.

One event, a screenshot, mock provider test or internal paper fill does not prove returns, reliability across all strategies or complete MVP acceptance. Governed promotion binds version/data comparisons and paper evidence plus human approval. Small samples remain limited even when the software executes correctly.

The October 7 package records supplied API/worker verification on `b58beda`, migration `a6manualdemo001`, received Watcher Telegram notification, historical Nested internal paper fill/Journal and successful BloFin demo account sync. GitHub confirms Vercel success; full acceptance CI #783 remains in progress at the documentation check. Fresh SFP recovery, existing Journal target repair and native BloFin demo order acceptance still need their own evidence. [Status](current_status.md) · [limitations](limitations_roadmap.md) · [two-week evaluation protocol](evaluation/two_week_paper_evaluation_protocol.md).

## Documentation and screenshot verification

A documentation-only change needs source-backed claims, declared-version/default checks, local links/paths, diagram syntax and docs-only scope. Record which checks actually ran and any unavailable renderer. Screenshot review needs authentic source/capture context and private-data screening; fixture/hardware/runtime evidence stay separate. [Capture guide](screenshots_checklist.md).

Historical acceptance JSON, test counts and exact-base handoffs remain preserved as dated evidence. Their existence does not establish a new exact-SHA release run.
