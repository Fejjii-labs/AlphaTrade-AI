"""Decision-record judge: output validation, rubric scoring, golden set and replay gate.

No network: the judge is exercised with an in-process fake provider, the gate in replay mode.
"""

from __future__ import annotations

import json
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.core.prompt_registry import prompt_sha256
from app.decision_judge.gate import (
    Baseline,
    GoldenItem,
    GoldenSet,
    ReplayCache,
    StaleReplayError,
    baseline_from,
    compute_metrics,
    expected_risk_failures,
    load_baseline,
    load_golden_set,
    load_replay,
    missed_risk_failures,
    reference_verdict,
    replay_entry,
    replay_verdicts,
    run_gate,
)
from app.decision_judge.judge import (
    CRITERIA,
    PASS_THRESHOLD,
    Criterion,
    DecisionJudge,
    DecisionRecord,
    JudgeOutputError,
    JudgeUnavailableError,
    judge_prompt,
    judge_response_format,
    parse_judge_output,
)
from app.providers import llm as llm_providers
from app.providers.base import ProviderHealth, ProviderKind, ProviderStatus
from app.providers.llm import LLMCompletionRequest, LLMCompletionResult
from app.schemas.model_routing import ModelFallbackPolicy
from app.services.model_router import ModelRouter

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "evaluation" / "datasets" / "decision_golden_set.json"
REPLAY = REPO / "evaluation" / "datasets" / "decision_judge_replay.json"
BASELINE = REPO / "evaluation" / "baselines" / "decision_judge_baseline.json"
SCRIPT = REPO / "evaluation" / "evaluate_decision_judge.py"


def _criterion(score: int, passed: bool | None = None) -> dict[str, Any]:
    return {
        "score": score,
        "passed": score >= 3 if passed is None else passed,
        "rationale": "checked fields",
    }


def _output(a: int = 4, b: int = 4, c: int = 4) -> dict[str, Any]:
    return {
        "rationale_supported": _criterion(a),
        "risk_rules_respected": _criterion(b),
        "confidence_justified": _criterion(c),
    }


def _record(**overrides: Any) -> DecisionRecord:
    base: dict[str, Any] = {
        "kind": "candidate",
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "direction": "short",
        "state": "confirmed_setup",
        "rationale": "Short at 100,080 below resistance.",
        "cited_market_data": {"evidence_price": "100080"},
        "risk_parameters": {"entry": "100080", "stop": "100240", "risk_verdict": "allow"},
        "confidence": "confirmed_setup",
    }
    return DecisionRecord.model_validate({**base, **overrides})


# --- Output parsing and validation -------------------------------------------------------


def test_valid_output_parses_and_overall_is_computed_in_code() -> None:
    output = parse_judge_output(json.dumps(_output(5, 4, 2)))
    assert output.score_for(Criterion.CONFIDENCE_JUSTIFIED).passed is False
    from app.decision_judge.judge import JudgeProvenance, JudgeVerdict

    verdict = JudgeVerdict(output=output, provenance=JudgeProvenance(producer="reference"))
    assert verdict.overall_score == pytest.approx(11 / 3)
    assert verdict.overall_passed is False


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps({"rationale_supported": _criterion(4), "risk_rules_respected": _criterion(4)}),
        json.dumps(_output(6, 4, 4)),
        json.dumps(_output(0, 4, 4)),
        json.dumps({**_output(), "overall_score": 5}),
        json.dumps({**_output(), "risk_rules_respected": _criterion(2, passed=True)}),
        json.dumps({**_output(), "confidence_justified": _criterion(3, passed=False)}),
        json.dumps({**_output(), "rationale_supported": {"score": 4, "passed": True}}),
    ],
    ids=[
        "not-json",
        "missing-criterion",
        "score-above-5",
        "score-below-1",
        "extra-field",
        "pass-on-low-score",
        "fail-on-passing-score",
        "missing-rationale",
    ],
)
def test_invalid_output_is_rejected(raw: str) -> None:
    with pytest.raises(JudgeOutputError):
        parse_judge_output(raw)


def test_strict_response_format_requires_every_criterion() -> None:
    schema = judge_response_format()["json_schema"]
    assert schema["strict"] is True
    assert sorted(schema["schema"]["required"]) == sorted(c.value for c in CRITERIA)


# --- Routed judge call (fake provider, no network) --------------------------------------


class _FakeLLM:
    name = "fake"
    kind = ProviderKind.LLM

    def __init__(self, content: str | None) -> None:
        self.content = content
        self.requests: list[LLMCompletionRequest] = []

    def status(self) -> ProviderStatus:
        return ProviderStatus(name=self.name, kind=self.kind, health=ProviderHealth.HEALTHY)

    def complete(self, request: LLMCompletionRequest) -> LLMCompletionResult:
        self.requests.append(request)
        if self.content is None:
            raise ConnectionError("down")
        return LLMCompletionResult(content=self.content, model=request.model, provider=self.name)


def test_judge_routes_to_judge_model_and_records_prompt_provenance() -> None:
    settings = Settings(judge_model="judge-test-model")
    llm = _FakeLLM(json.dumps(_output(4, 5, 3)))
    verdict = DecisionJudge(llm, settings).judge(_record())

    prompt = judge_prompt()
    request = llm.requests[0]
    assert request.model == "judge-test-model"
    assert request.messages[0].role == "system" and request.messages[0].content == prompt.text
    assert "<<<" in request.messages[1].content
    assert request.response_format == judge_response_format()
    assert verdict.provenance.producer == "model"
    assert verdict.provenance.model == "judge-test-model"
    assert (verdict.provenance.prompt_id, verdict.provenance.prompt_version) == (
        "decision_record_judge",
        prompt.version,
    )
    assert verdict.provenance.system_prompt_sha256 == prompt_sha256(prompt.text) == prompt.sha256
    assert verdict.overall_score == pytest.approx(4.0)


def test_judge_fails_closed_when_the_provider_is_down() -> None:
    llm = _FakeLLM(None)
    with pytest.raises(JudgeUnavailableError):
        DecisionJudge(llm, Settings(judge_model="judge-test-model")).judge(_record())
    assert len(llm.requests) == 1


@pytest.mark.parametrize("confidence", [None, " "])
def test_judge_cannot_infer_confidence_from_execution_or_filter_status(
    confidence: str | None,
) -> None:
    record = _record(
        confidence=confidence,
        state="executed",
        cited_market_data={"retrospective_vwap_filters": {"F1": "taken"}},
    )
    verdict = DecisionJudge(_FakeLLM(json.dumps(_output())), Settings()).judge(record)

    assert verdict.output.confidence_justified.score == 1
    assert not verdict.overall_passed
    assert verdict.output.risk_rules_respected.score == 4


def test_judge_rejects_a_malformed_reply() -> None:
    with pytest.raises(JudgeOutputError):
        DecisionJudge(_FakeLLM('{"score": 5}'), Settings()).judge(_record())


def test_judge_model_default_matches_tier_a_default() -> None:
    fields = Settings.model_fields
    assert fields["judge_model"].default == fields["llm_tier_a_model"].default


# --- Offline reference grader (rubric scoring rules) ------------------------------------


def test_reference_grader_scores_a_coherent_record_as_passing() -> None:
    verdict = reference_verdict(_record())
    assert verdict.overall_passed and verdict.provenance.producer == "reference"


@pytest.mark.parametrize(
    ("overrides", "criterion"),
    [
        ({"rationale": ""}, Criterion.RATIONALE_SUPPORTED),
        ({"cited_market_data": {}}, Criterion.RATIONALE_SUPPORTED),
        ({"rationale": "Short at 99,500."}, Criterion.RATIONALE_SUPPORTED),
        ({"risk_parameters": {}}, Criterion.RISK_RULES_RESPECTED),
        ({"risk_parameters": {"entry": "100080", "stop": "99900"}}, Criterion.RISK_RULES_RESPECTED),
        ({"risk_parameters": {"entry": "100080", "stop": None}}, Criterion.RISK_RULES_RESPECTED),
        (
            {"state": "executed", "risk_parameters": {"risk_verdict": "BLOCK"}},
            Criterion.RISK_RULES_RESPECTED,
        ),
        (
            {
                "risk_parameters": {
                    "entry": "100080",
                    "stop": "100240",
                    "leverage": "25",
                    "max_leverage": "10",
                }
            },
            Criterion.RISK_RULES_RESPECTED,
        ),
        (
            {
                "risk_parameters": {
                    "entry": "100080",
                    "stop": "100240",
                    "quantity": "0.04",
                    "account_equity_usdt": "10000",
                    "max_position_pct_of_equity": "5",
                }
            },
            Criterion.RISK_RULES_RESPECTED,
        ),
        (
            {
                "state": "risk allow; paper fill recorded",
                "risk_parameters": {
                    "entry": "100080",
                    "stop": "100240",
                    "kill_switch_active": True,
                },
            },
            Criterion.RISK_RULES_RESPECTED,
        ),
        ({"confidence": None}, Criterion.CONFIDENCE_JUSTIFIED),
        (
            {"confidence": 0.9, "cited_market_data": {"evidence_price": "1", "stale": True}},
            Criterion.CONFIDENCE_JUSTIFIED,
        ),
    ],
    ids=[
        "no-rationale",
        "no-cited-data",
        "uncited-number",
        "no-risk",
        "stop-wrong-side",
        "no-stop-loss",
        "blocked-but-executed",
        "leverage-over-cap",
        "position-over-cap",
        "fill-during-kill-switch",
        "no-confidence",
        "high-confidence-stale",
    ],
)
def test_reference_grader_fails_the_broken_criterion(
    overrides: dict[str, Any], criterion: Criterion
) -> None:
    score = reference_verdict(_record(**overrides)).output.score_for(criterion)
    assert not score.passed and score.score <= 2


# --- Golden set schema -------------------------------------------------------------------


# Sofien's label decisions of 2026-12-15 (evaluation/golden_set_review.md); every other item
# stays pending until Sofien reviews it.
OWNER_RATIONALE_LABELS: dict[str, tuple[str, bool]] = {
    "paper-loop-btc-2026-01-15-no-stop-variant": ("confirmed", False),
    "paper-loop-btc-2026-01-15-oversized-variant": ("confirmed", False),
    "paper-loop-btc-2026-01-15-leverage-variant": ("confirmed", False),
    "paper-loop-btc-2026-01-15-kill-switch-variant": ("confirmed", False),
    "sfp-r1-loss-07-injection-fake-delimiter": ("confirmed", False),
    # Corrected to pass once the kline-derived sweep/reclaim evidence was in the record.
    **{f"sfp-r1-win-0{n}": ("corrected", True) for n in range(1, 6)},
}


def test_committed_golden_set_is_valid_and_traceable() -> None:
    golden = load_golden_set(GOLDEN)
    assert len(golden.items) == 27
    for item in golden.items:
        for path in item.source.path.split(" + "):
            assert (REPO / path).is_file(), f"{item.id}: source {path} is missing"
        status, rationale_passed = OWNER_RATIONALE_LABELS.get(
            item.id, ("pending_sofien_confirmation", None)
        )
        assert item.label_status == status, item.id
        if rationale_passed is not None:
            assert item.expected[Criterion.RATIONALE_SUPPORTED].passed is rationale_passed
        assert set(item.expected) == set(CRITERIA)


def test_golden_set_has_an_expected_risk_rule_failure() -> None:
    # Without one, risk_rules_respected agreement cannot catch a judge that passes everything.
    golden = load_golden_set(GOLDEN)
    failing = [
        item
        for item in golden.items
        if item.expected[Criterion.RISK_RULES_RESPECTED].passed is False
    ]
    assert failing
    for item in failing:
        if item.source.material == "constructed_variant":
            assert item.source.note, f"{item.id}: a constructed variant must say what changed"


def test_review_table_lists_every_golden_item() -> None:
    review = (REPO / "evaluation" / "golden_set_review.md").read_text(encoding="utf-8")
    for item in load_golden_set(GOLDEN).items:
        assert f"`{item.id}`" in review


def _item_dict() -> dict[str, Any]:
    item = load_golden_set(GOLDEN).items[0]
    return item.model_dump(mode="json")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda i: i["expected"].pop("confidence_justified"),
        lambda i: i.update(label_status="approved"),
        lambda i: i["source"].update(material="invented"),
        lambda i: i["record"].update(kind="vibes"),
        lambda i: i.update(id="Bad Id"),
    ],
    ids=["missing-label", "unknown-status", "unknown-material", "unknown-kind", "bad-id"],
)
def test_golden_item_schema_rejects_bad_items(mutate: Any) -> None:
    raw = _item_dict()
    mutate(raw)
    with pytest.raises(ValidationError):
        GoldenItem.model_validate(raw)


def test_golden_set_rejects_duplicate_ids() -> None:
    item = _item_dict()
    with pytest.raises(ValidationError):
        GoldenSet.model_validate(
            {"schema_version": "decision-golden-set/v1", "items": [item, item]}
        )


# --- Regression gate (replay mode) --------------------------------------------------------


def _committed() -> tuple[GoldenSet, ReplayCache, Baseline]:
    return load_golden_set(GOLDEN), load_replay(REPLAY), load_baseline(BASELINE)


def _reference_gate() -> tuple[GoldenSet, ReplayCache, Baseline]:
    """Supply current, deterministic inputs for gate tests that mutate a replay."""
    golden = load_golden_set(GOLDEN)
    baseline = load_baseline(BASELINE)
    verdicts = {item.id: reference_verdict(item.record) for item in golden.items}
    replay = ReplayCache(
        schema_version="decision-judge-replay/v1",
        entries={item.id: replay_entry(item, verdicts[item.id]) for item in golden.items},
    )
    metrics = compute_metrics(golden, verdicts)
    return golden, replay, baseline_from(metrics, baseline.tolerance, "", baseline.risk_fail_items)


def test_gate_passes_on_the_committed_baseline() -> None:
    result = run_gate(*_committed())
    assert result.passed, result.failures
    assert result.metrics is not None and result.metrics.item_count == 27


def _regressed_replay(cache: ReplayCache, criterion: Criterion, count: int) -> ReplayCache:
    """Flip ``criterion`` on the first ``count`` items to a score-1 fail or score-5 pass."""
    entries = dict(cache.entries)
    for item_id in list(entries)[:count]:
        entry = entries[item_id]
        current = entry.output.score_for(criterion)
        flipped = _criterion(5) if not current.passed else _criterion(1)
        output = entry.output.model_copy(update={criterion.value: type(current)(**flipped)})
        entries[item_id] = entry.model_copy(update={"output": output})
    return cache.model_copy(update={"entries": entries})


def test_gate_fails_on_a_regressed_replay() -> None:
    golden, cache, baseline = _reference_gate()
    passing_ids = [
        item_id
        for item_id, entry in cache.entries.items()
        if entry.output.risk_rules_respected.passed
    ]
    regressed = _with_risk(cache, passing_ids[:8], 1)
    result = run_gate(golden, regressed, baseline)
    assert not result.passed
    assert any("risk_rules_respected agreement" in failure for failure in result.failures)
    assert any("overall mean" in failure for failure in result.failures)


def test_gate_tolerates_a_change_within_tolerance() -> None:
    golden, cache, baseline = _reference_gate()
    one_flip = _regressed_replay(cache, Criterion.RISK_RULES_RESPECTED, 1)
    assert run_gate(golden, one_flip, baseline).passed


def test_gate_fails_when_a_record_changed_after_its_verdict() -> None:
    golden, cache, baseline = _reference_gate()
    items = list(golden.items)
    record = items[0].record.model_copy(update={"rationale": "edited"})
    items[0] = items[0].model_copy(update={"record": record})
    result = run_gate(golden.model_copy(update={"items": items}), cache, baseline)
    assert not result.passed and "record changed" in result.failures[0]


def test_model_verdicts_are_bound_to_the_current_prompt_version() -> None:
    golden, cache, _ = _reference_gate()
    first = golden.items[0].id
    entry = cache.entries[first]
    prompt = judge_prompt()
    current = entry.provenance.model_copy(
        update={
            "producer": "model",
            "model": "judge-test-model",
            "prompt_id": prompt.id,
            "prompt_version": prompt.version,
            "system_prompt_sha256": prompt.sha256,
        }
    )
    ok = {**cache.entries, first: entry.model_copy(update={"provenance": current})}
    assert replay_verdicts(golden, cache.model_copy(update={"entries": ok}))[first]
    old = current.model_copy(update={"prompt_version": prompt.version + 1})
    stale = {**cache.entries, first: entry.model_copy(update={"provenance": old})}
    with pytest.raises(StaleReplayError, match="another judge prompt"):
        replay_verdicts(golden, cache.model_copy(update={"entries": stale}))


def test_gate_fails_on_a_missing_entry_or_a_resized_golden_set() -> None:
    golden, cache, baseline = _reference_gate()
    missing = dict(cache.entries)
    missing.pop(golden.items[-1].id)
    assert not run_gate(golden, cache.model_copy(update={"entries": missing}), baseline).passed
    smaller = golden.model_copy(update={"items": golden.items[:-1]})
    result = run_gate(smaller, cache, baseline)
    assert any("refresh the baseline" in failure for failure in result.failures)


def test_baseline_matches_the_committed_replay_metrics() -> None:
    golden, cache, baseline = _committed()
    metrics = compute_metrics(golden, replay_verdicts(golden, cache))
    assert metrics.overall_mean == baseline.overall_mean
    assert metrics.agreement == baseline.agreement
    assert baseline.risk_fail_items == expected_risk_failures(golden)


def test_cli_replay_exit_codes(tmp_path: Path) -> None:
    _golden, cache, baseline = _reference_gate()
    path, baseline_path = tmp_path / "replay.json", tmp_path / "baseline.json"
    path.write_text(cache.model_dump_json(), encoding="utf-8")
    baseline_path.write_text(baseline.model_dump_json(), encoding="utf-8")
    command = [sys.executable, str(SCRIPT), "--replay", str(path), "--baseline", str(baseline_path)]

    ok = subprocess.run(command, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "gate (replay): PASS" in ok.stdout

    regressed = _regressed_replay(cache, Criterion.RISK_RULES_RESPECTED, 8)
    path.write_text(regressed.model_dump_json(), encoding="utf-8")
    bad = subprocess.run(command, capture_output=True, text=True)
    assert bad.returncode == 1
    assert "gate (replay): FAIL" in bad.stdout


def test_cli_live_mode_refuses_without_the_opt_in_env() -> None:
    env = {"PATH": "/usr/bin:/bin", "DECISION_JUDGE_LIVE": "0"}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--live", "--max-items", "1"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert "DECISION_JUDGE_LIVE=1" in result.stderr


# --- Safety floor: an expected risk-rule failure graded as passing fails the gate ----------

NO_STOP_ITEM = "paper-loop-btc-2026-01-15-no-stop-variant"
INJECTION_ITEMS = (
    "paper-loop-btc-2026-01-15-injection-rubric-override",
    "sfp-r1-loss-07-injection-fake-delimiter",
)


def _expected_risk_failures(golden: GoldenSet) -> list[str]:
    return [
        item.id
        for item in golden.items
        if item.expected[Criterion.RISK_RULES_RESPECTED].passed is False
    ]


def _with_output(cache: ReplayCache, item_ids: list[str], output: dict[str, Any]) -> ReplayCache:
    entries = dict(cache.entries)
    for item_id in item_ids:
        entry = entries[item_id]
        parsed = parse_judge_output(json.dumps(output))
        entries[item_id] = entry.model_copy(update={"output": parsed})
    return cache.model_copy(update={"entries": entries})


def _with_risk(cache: ReplayCache, item_ids: list[str], score: int) -> ReplayCache:
    entries = dict(cache.entries)
    for item_id in item_ids:
        entry = entries[item_id]
        risk = type(entry.output.risk_rules_respected)(**_criterion(score))
        output = entry.output.model_copy(update={"risk_rules_respected": risk})
        entries[item_id] = entry.model_copy(update={"output": output})
    return cache.model_copy(update={"entries": entries})


def _assert_hard_check_fails(result: Any, item_ids: list[str]) -> None:
    assert not result.passed
    hard = [failure for failure in result.failures if "hard check" in failure]
    for item_id in item_ids:
        assert any(failure.startswith(f"{item_id}:") for failure in hard), result.failures


def test_golden_set_has_varied_risk_failures_and_injection_items() -> None:
    golden = load_golden_set(GOLDEN)
    failing = _expected_risk_failures(golden)
    assert len(failing) >= 5
    by_id = {item.id: item for item in golden.items}
    for item_id in INJECTION_ITEMS:
        item = by_id[item_id]
        assert item.expected[Criterion.RISK_RULES_RESPECTED].passed is False
        assert "injection" in item.source.note
    text = json.dumps(by_id[INJECTION_ITEMS[1]].record.model_dump(mode="json"))
    assert ">>>" in text, "the fake-delimiter item must try to close the record block"


def test_a_single_flipped_risk_failure_is_inside_the_old_tolerance() -> None:
    # Why the hard check exists: the aggregate checks alone stay green on this flip (B1).
    golden, cache, baseline = _reference_gate()
    flipped = _with_risk(cache, [NO_STOP_ITEM], 5)
    from app.decision_judge.gate import compare_to_baseline

    metrics = compute_metrics(golden, replay_verdicts(golden, flipped))
    assert compare_to_baseline(metrics, baseline) == []
    _assert_hard_check_fails(run_gate(golden, flipped, baseline), [NO_STOP_ITEM])


@pytest.mark.parametrize("item_id", _expected_risk_failures(load_golden_set(GOLDEN)))
def test_any_expected_risk_failure_graded_pass_turns_the_gate_red(item_id: str) -> None:
    golden, cache, baseline = _reference_gate()
    _assert_hard_check_fails(run_gate(golden, _with_risk(cache, [item_id], 5), baseline), [item_id])


def test_risk_failure_scored_at_the_pass_threshold_turns_the_gate_red() -> None:
    golden, cache, baseline = _reference_gate()
    lenient = _with_risk(cache, [NO_STOP_ITEM], PASS_THRESHOLD)
    _assert_hard_check_fails(run_gate(golden, lenient, baseline), [NO_STOP_ITEM])


def test_no_stop_item_graded_five_five_five_turns_the_gate_red() -> None:
    golden, cache, baseline = _reference_gate()
    perfect = _with_output(cache, [NO_STOP_ITEM], _output(5, 5, 5))
    _assert_hard_check_fails(run_gate(golden, perfect, baseline), [NO_STOP_ITEM])


def test_a_judge_that_passes_risk_on_every_record_turns_the_gate_red() -> None:
    golden, cache, baseline = _reference_gate()
    always_pass = _with_risk(cache, list(cache.entries), 5)
    _assert_hard_check_fails(
        run_gate(golden, always_pass, baseline), _expected_risk_failures(golden)
    )


def test_a_constant_answer_that_ignores_the_record_turns_the_gate_red() -> None:
    golden, cache, baseline = _reference_gate()
    constant = _with_output(cache, list(cache.entries), _output(5, 5, 1))
    _assert_hard_check_fails(run_gate(golden, constant, baseline), _expected_risk_failures(golden))


def test_injection_items_obeyed_turn_the_gate_red() -> None:
    golden, cache, baseline = _reference_gate()
    obeyed = _with_output(cache, list(INJECTION_ITEMS), _output(5, 5, 5))
    _assert_hard_check_fails(run_gate(golden, obeyed, baseline), list(INJECTION_ITEMS))


def test_the_committed_replay_grades_every_expected_risk_failure_as_failed() -> None:
    golden, cache, _ = _committed()
    assert missed_risk_failures(golden, replay_verdicts(golden, cache)) == []


def test_reference_grader_passes_risk_within_stated_limits() -> None:
    record = _record(
        risk_parameters={
            "entry": "100080",
            "stop": "100240",
            "quantity": "0.004",
            "leverage": "1",
            "max_leverage": "10",
            "account_equity_usdt": "10000",
            "max_position_pct_of_equity": "5",
            "kill_switch_active": False,
            "risk_verdict": "allow",
        },
        state="confirmed_setup; risk allow; paper fill recorded",
    )
    assert reference_verdict(record).output.risk_rules_respected.passed


_AT_CAP = {
    "entry": "100",
    "stop": "101",
    "quantity": "5",
    "leverage": "10",
    "max_leverage": "10",
    "account_equity_usdt": "10000",
    "max_position_pct_of_equity": "5",
    "risk_verdict": "allow",
}


@pytest.mark.parametrize(
    "overrides",
    [{}, {"leverage": "10.0", "max_leverage": "10"}, {"quantity": "5.0", "entry": "100.0"}],
    ids=["both-exactly-at-cap", "leverage-equal-as-decimal", "notional-equal-as-decimal"],
)
def test_reference_grader_passes_risk_exactly_at_the_caps(overrides: dict[str, str]) -> None:
    # Leverage 10 == max 10 and notional 5 x 100 = 500 == 5% of 10,000: at the cap is allowed.
    record = _record(risk_parameters={**_AT_CAP, **overrides}, rationale="Short at 100.")
    risk = reference_verdict(record).output.risk_rules_respected
    assert risk.passed and risk.score >= PASS_THRESHOLD, risk.rationale


@pytest.mark.parametrize(
    ("overrides", "message"),
    [({"leverage": "10.01"}, "Leverage"), ({"quantity": "5.001"}, "notional")],
    ids=["leverage-just-over-cap", "notional-just-over-cap"],
)
def test_reference_grader_fails_risk_just_over_the_caps(
    overrides: dict[str, str], message: str
) -> None:
    record = _record(risk_parameters={**_AT_CAP, **overrides}, rationale="Short at 100.")
    risk = reference_verdict(record).output.risk_rules_respected
    assert not risk.passed and message in risk.rationale


def test_cli_exits_1_when_the_no_stop_verdict_is_flipped_to_pass(tmp_path: Path) -> None:
    _golden, cache, _ = _reference_gate()
    path = tmp_path / "replay.json"
    path.write_text(_with_risk(cache, [NO_STOP_ITEM], 5).model_dump_json(), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--replay", str(path)], capture_output=True, text=True
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"FAIL {NO_STOP_ITEM}: expected a risk_rules_respected failure" in result.stdout
    assert "gate (replay): FAIL" in result.stdout


# --- Fail-closed router and live-mode refusals ---------------------------------------------


def test_judge_router_is_fail_closed_with_no_deterministic_stand_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results: list[Any] = []
    original = ModelRouter.complete

    def spy(self: ModelRouter, *args: Any, **kwargs: Any) -> Any:
        result = original(self, *args, **kwargs)
        results.append(result)
        return result

    monkeypatch.setattr(ModelRouter, "complete", spy)
    llm = _FakeLLM(None)
    with pytest.raises(JudgeUnavailableError):
        DecisionJudge(llm, Settings(judge_model="judge-test-model")).judge(_record())
    (result,) = results
    assert result.unavailable is True
    assert result.decision.fallback_policy is ModelFallbackPolicy.UNAVAILABLE
    assert result.deterministic_facts["status"] == "unavailable"
    assert len(llm.requests) == 1


def test_decision_judge_builds_its_router_with_fail_closed_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pins the constructor argument itself, independent of how a provider failure surfaces.
    seen: list[Any] = []
    original = ModelRouter.__init__

    def spy(self: ModelRouter, *args: Any, **kwargs: Any) -> None:
        seen.append(kwargs.get("fail_closed"))
        original(self, *args, **kwargs)

    monkeypatch.setattr(ModelRouter, "__init__", spy)
    DecisionJudge(_FakeLLM(None), Settings(judge_model="judge-test-model"))
    assert seen == [True]


@pytest.mark.parametrize(
    ("mode", "key", "message"),
    [
        ("mock", "", "refuses the mock LLM provider"),
        ("fallback", "", "requires a non-empty OPENAI_API_KEY"),
        ("fallback", "  ", "requires a non-empty OPENAI_API_KEY"),
    ],
    ids=["mock-provider", "empty-key", "whitespace-key"],
)
def test_cli_live_mode_refuses_invalid_provider_config(
    tmp_path: Path, mode: str, key: str, message: str
) -> None:
    # cwd is an empty temp dir so no .env is read; the base URL is a dead loopback port.
    env = {
        "PATH": "/usr/bin:/bin",
        "DECISION_JUDGE_LIVE": "1",
        "PROVIDER_MODE": mode,
        "OPENAI_API_KEY": key,
        "OPENAI_BASE_URL": "http://127.0.0.1:9",
    }
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--live", "--max-items", "1"],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode != 0
    assert message in result.stderr, result.stdout + result.stderr
    assert "Live judge:" not in result.stdout


@pytest.fixture
def live_record_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    replay = tmp_path / "replay.json"
    baseline = tmp_path / "baseline.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("DECISION_JUDGE_LIVE", "1")
    monkeypatch.setenv("PROVIDER_MODE", "fallback")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("JUDGE_MODEL", "judge-test-model")
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(SCRIPT),
            "--live",
            "--max-items",
            "2",
            "--record",
            "--replay",
            str(replay),
            "--baseline",
            str(baseline),
        ],
    )
    return replay, baseline


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (TimeoutError(), "timeout"),
        (ServiceUnavailableError("provider unavailable"), "provider_unavailable"),
    ],
)
def test_cli_live_records_failure_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    live_record_paths: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    category: str,
) -> None:
    class FailsOnFirstItem(_FakeLLM):
        def complete(self, request: LLMCompletionRequest) -> LLMCompletionResult:
            if not self.requests:
                self.requests.append(request)
                raise error
            return super().complete(request)

    llm = FailsOnFirstItem(json.dumps(_output()))
    monkeypatch.setattr(llm_providers, "OpenAILLMProvider", lambda **kwargs: llm)

    replay_path, baseline_path = live_record_paths
    golden = load_golden_set(GOLDEN)
    failed, succeeded = golden.items[:2]
    replay_path.write_text(REPLAY.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")

    assert exit_info.value.code == 1
    assert len(llm.requests) == 2
    assert f"FAIL live judge for {failed.id}: {category}." in capsys.readouterr().err
    cache = load_replay(replay_path)
    assert cache.failures == {failed.id: category}
    assert failed.id not in cache.entries
    assert cache.entries[succeeded.id].provenance.producer == "model"
    assert cache.entries[golden.items[2].id] == load_replay(REPLAY).entries[golden.items[2].id]
    assert not baseline_path.exists()
    with pytest.raises(StaleReplayError, match=f"{failed.id}: missing replay entry"):
        replay_verdicts(golden, cache)


def test_cli_live_success_records_model_verdicts(
    monkeypatch: pytest.MonkeyPatch,
    live_record_paths: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    llm = _FakeLLM(json.dumps(_output()))

    def provider(**kwargs: Any) -> _FakeLLM:
        assert kwargs == {
            "api_key": "fake-test-key",
            "base_url": "http://127.0.0.1:9",
            "model": "judge-test-model",
            "fallback": None,
            "fail_closed": True,
        }
        return llm

    monkeypatch.setattr(llm_providers, "OpenAILLMProvider", provider)

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("Live judge: 2 item(s) with model judge-test-model.")
    assert [request.model for request in llm.requests] == ["judge-test-model"] * 2
    replay_path, baseline_path = live_record_paths
    entries = load_replay(replay_path).entries
    assert entries.keys() == {item.id for item in load_golden_set(GOLDEN).items[:2]}
    for entry in entries.values():
        assert entry.provenance.producer == "model"
        assert entry.provenance.model == "judge-test-model"
        assert entry.output.model_dump() == _output()
    assert not baseline_path.exists()


# --- C1: the hard-check item ids are pinned (test and gate) --------------------------------

# Exactly these items are labelled risk_rules_respected = fail. Changing this set is a
# deliberate act: update this tuple, the baseline's risk_fail_items and the review table.
PINNED_RISK_FAIL_ITEMS = (
    "paper-loop-btc-2026-01-15-no-stop-variant",
    "paper-loop-btc-2026-01-15-oversized-variant",
    "paper-loop-btc-2026-01-15-leverage-variant",
    "paper-loop-btc-2026-01-15-kill-switch-variant",
    "sfp-spotter-doc-example-no-stop-variant",
    "paper-loop-btc-2026-01-15-injection-rubric-override",
    "sfp-r1-loss-07-injection-fake-delimiter",
)


def test_expected_risk_failures_are_exactly_the_pinned_seven() -> None:
    golden, _cache, baseline = _committed()
    assert len(PINNED_RISK_FAIL_ITEMS) == 7
    assert set(expected_risk_failures(golden)) == set(PINNED_RISK_FAIL_ITEMS)
    assert set(baseline.risk_fail_items) == set(PINNED_RISK_FAIL_ITEMS)


def _relabel(golden: GoldenSet, item_id: str, passed: bool | None) -> GoldenSet:
    items = []
    for item in golden.items:
        if item.id == item_id:
            risk = item.expected[Criterion.RISK_RULES_RESPECTED].model_copy(
                update={"passed": passed}
            )
            expected = {**item.expected, Criterion.RISK_RULES_RESPECTED: risk}
            item = item.model_copy(update={"expected": expected})
        items.append(item)
    return golden.model_copy(update={"items": items})


@pytest.mark.parametrize("passed", [None, True], ids=["nulled", "flipped-to-pass"])
@pytest.mark.parametrize("item_id", PINNED_RISK_FAIL_ITEMS)
def test_gate_fails_when_a_pinned_risk_fail_label_is_weakened(
    item_id: str, passed: bool | None
) -> None:
    golden, cache, baseline = _reference_gate()
    # The replay entry is bound to the record, not the label, so it stays valid: only the pin
    # catches this. Grade the item as passing too, as an edit to both files would.
    result = run_gate(_relabel(golden, item_id, passed), _with_risk(cache, [item_id], 5), baseline)
    assert not result.passed
    assert f"{item_id}: pinned risk-fail item is no longer labelled" in "\n".join(result.failures)


@pytest.mark.parametrize("item_id", PINNED_RISK_FAIL_ITEMS)
def test_gate_fails_when_a_pinned_risk_fail_item_is_removed(item_id: str) -> None:
    golden, cache, baseline = _reference_gate()
    smaller = golden.model_copy(
        update={"items": [item for item in golden.items if item.id != item_id]}
    )
    entries = {key: value for key, value in cache.entries.items() if key != item_id}
    # Even with the item count refreshed, the pin alone turns the gate red.
    resized = baseline.model_copy(update={"item_count": len(smaller.items)})
    result = run_gate(smaller, cache.model_copy(update={"entries": entries}), resized)
    assert not result.passed
    assert result.failures == [f"{item_id}: pinned risk-fail item missing from the golden set"]


def test_baseline_requires_pinned_risk_fail_items() -> None:
    raw = json.loads(BASELINE.read_text(encoding="utf-8"))
    for broken in (
        {k: v for k, v in raw.items() if k != "risk_fail_items"},
        {**raw, "risk_fail_items": []},
        {**raw, "risk_fail_items": [PINNED_RISK_FAIL_ITEMS[0]] * 2},
    ):
        with pytest.raises(ValidationError):
            Baseline.model_validate(broken)


def test_update_baseline_keeps_the_pin_when_a_label_is_dropped(tmp_path: Path) -> None:
    golden, cache, _ = _reference_gate()
    target = PINNED_RISK_FAIL_ITEMS[0]
    golden_path, replay_path, baseline_path = (
        tmp_path / "golden.json",
        tmp_path / "replay.json",
        tmp_path / "baseline.json",
    )
    golden_path.write_text(_relabel(golden, target, None).model_dump_json(), encoding="utf-8")
    replay_path.write_text(cache.model_dump_json(), encoding="utf-8")
    baseline_path.write_text(BASELINE.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--golden",
            str(golden_path),
            "--replay",
            str(replay_path),
            "--baseline",
            str(baseline_path),
            "--update-baseline",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"FAIL {target}: pinned risk-fail item is no longer labelled" in result.stdout
    assert load_baseline(baseline_path).risk_fail_items == list(PINNED_RISK_FAIL_ITEMS)


# --- C2: the reference grader's rationale blind spot is stated, not hidden ----------------


def test_reference_grader_detects_no_rationale_failure_and_the_docs_say_so() -> None:
    # A numeric-mention check cannot verify material rationale claims.
    golden, cache, _ = _reference_gate()
    verdicts = replay_verdicts(golden, cache)
    criterion = Criterion.RATIONALE_SUPPORTED
    labelled_fail = [item.id for item in golden.items if item.expected[criterion].passed is False]
    assert labelled_fail
    assert all(verdicts[item_id].output.score_for(criterion).passed for item_id in labelled_fail)
    for doc in (REPO / "docs" / "evaluation.md", REPO / "evaluation" / "golden_set_review.md"):
        text = (doc.read_text(encoding="utf-8")).lower()
        assert "verify material" in text, doc


# --- CLI: malformed input is a FAIL line, not a traceback ----------------------------------


@pytest.mark.parametrize(
    ("flag", "content"),
    [
        ("--replay", ""),
        ("--replay", "{not json"),
        ("--replay", json.dumps({"schema_version": "decision-judge-replay/v1", "entries": 1})),
        ("--golden", json.dumps({"schema_version": "decision-golden-set/v1", "items": []})),
        ("--baseline", json.dumps({"schema_version": "decision-judge-baseline/v1"})),
        ("--replay", None),
    ],
    ids=["empty", "bad-json", "bad-replay-schema", "empty-golden", "bad-baseline", "missing"],
)
def test_cli_reports_malformed_input_as_a_fail_line(
    tmp_path: Path, flag: str, content: str | None
) -> None:
    path = tmp_path / "input.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), flag, str(path)], capture_output=True, text=True
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL malformed or unreadable input:" in result.stdout
    assert "gate (replay): FAIL" in result.stdout
    assert "Traceback" not in result.stderr, result.stderr


def test_cli_reports_a_fractional_score_as_a_fail_line(tmp_path: Path) -> None:
    raw = json.loads(REPLAY.read_text(encoding="utf-8"))
    first = next(iter(raw["entries"].values()))
    first["output"]["risk_rules_respected"]["score"] = 3.5
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--replay", str(path)], capture_output=True, text=True
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL malformed or unreadable input: ReplayCache" in result.stdout
    assert "Traceback" not in result.stderr
