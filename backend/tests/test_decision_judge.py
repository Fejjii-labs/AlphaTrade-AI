"""Decision-record judge: output validation, rubric scoring, golden set and replay gate.

No network: the judge is exercised with an in-process fake provider, the gate in replay mode.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.prompt_registry import prompt_sha256
from app.decision_judge.gate import (
    Baseline,
    GoldenItem,
    GoldenSet,
    ReplayCache,
    StaleReplayError,
    compute_metrics,
    load_baseline,
    load_golden_set,
    load_replay,
    reference_verdict,
    replay_verdicts,
    run_gate,
)
from app.decision_judge.judge import (
    CRITERIA,
    Criterion,
    DecisionJudge,
    DecisionRecord,
    JudgeOutputError,
    JudgeUnavailableError,
    judge_prompt,
    judge_response_format,
    parse_judge_output,
)
from app.providers.base import ProviderHealth, ProviderKind, ProviderStatus
from app.providers.llm import LLMCompletionRequest, LLMCompletionResult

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


def test_committed_golden_set_is_valid_and_traceable() -> None:
    golden = load_golden_set(GOLDEN)
    assert len(golden.items) == 21
    for item in golden.items:
        for path in item.source.path.split(" + "):
            assert (REPO / path).is_file(), f"{item.id}: source {path} is missing"
        assert item.label_status == "pending_sofien_confirmation"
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


def test_gate_passes_on_the_committed_baseline() -> None:
    result = run_gate(*_committed())
    assert result.passed, result.failures
    assert result.metrics is not None and result.metrics.item_count == 21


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
    golden, cache, baseline = _committed()
    regressed = _regressed_replay(cache, Criterion.RISK_RULES_RESPECTED, 6)
    result = run_gate(golden, regressed, baseline)
    assert not result.passed
    assert any("risk_rules_respected agreement" in failure for failure in result.failures)
    assert any("overall mean" in failure for failure in result.failures)


def test_gate_tolerates_a_change_within_tolerance() -> None:
    golden, cache, baseline = _committed()
    one_flip = _regressed_replay(cache, Criterion.RISK_RULES_RESPECTED, 1)
    assert run_gate(golden, one_flip, baseline).passed


def test_gate_fails_when_a_record_changed_after_its_verdict() -> None:
    golden, cache, baseline = _committed()
    items = list(golden.items)
    record = items[0].record.model_copy(update={"rationale": "edited"})
    items[0] = items[0].model_copy(update={"record": record})
    result = run_gate(golden.model_copy(update={"items": items}), cache, baseline)
    assert not result.passed and "record changed" in result.failures[0]


def test_model_verdicts_are_bound_to_the_current_prompt_version() -> None:
    golden, cache, _ = _committed()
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
    golden, cache, baseline = _committed()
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


def test_cli_replay_exit_codes(tmp_path: Path) -> None:
    ok = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "gate (replay): PASS" in ok.stdout

    _golden, cache, _ = _committed()
    regressed = _regressed_replay(cache, Criterion.RATIONALE_SUPPORTED, 8)
    path = tmp_path / "replay.json"
    path.write_text(regressed.model_dump_json(), encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(SCRIPT), "--replay", str(path)], capture_output=True, text=True
    )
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
