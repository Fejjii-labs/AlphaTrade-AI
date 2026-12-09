"""Golden set, replay cache and regression gate for the decision-record judge.

The gate is offline and deterministic by default: it reads recorded verdicts from the replay
cache, never a provider. Each replay entry is bound to the SHA-256 of the record it graded and,
for model verdicts, to the current judge prompt version and hash, so a changed record or prompt
fails the gate as stale instead of silently reusing an old verdict.

Metrics: the mean overall score (mean of the three criterion scores per item) and, per
criterion, the share of labelled items whose pass/fail agrees with the expected label. The gate
fails when either drops below the committed baseline by more than its tolerance.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.decision_judge.judge import (
    CRITERIA,
    PASS_THRESHOLD,
    Criterion,
    CriterionScore,
    DecisionRecord,
    JudgeOutput,
    JudgeProvenance,
    JudgeVerdict,
    judge_prompt,
)

GOLDEN_SCHEMA = "decision-golden-set/v1"
REPLAY_SCHEMA = "decision-judge-replay/v1"
BASELINE_SCHEMA = "decision-judge-baseline/v1"
REFERENCE_GRADER = "offline-reference-grader/v2"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceRef(_Frozen):
    path: str = Field(min_length=1)
    pointer: str = Field(min_length=1, description="JSON pointer, line range or test name")
    # constructed_variant: a copy of another item's source with one field changed on purpose
    # (for an expected-fail case no recorded source shows); the note must say what changed.
    material: Literal[
        "recorded_evidence",
        "test_fixture",
        "research_output",
        "documentation_example",
        "constructed_variant",
    ]
    note: str = ""


class ExpectedCriterion(_Frozen):
    # None: the record gives the reviewer nothing to decide on; excluded from agreement.
    passed: bool | None
    why: str = Field(min_length=1, max_length=400)


class GoldenItem(_Frozen):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,79}$")
    source: SourceRef
    record: DecisionRecord
    expected: dict[Criterion, ExpectedCriterion]
    label_status: Literal["pending_sofien_confirmation", "confirmed", "corrected"]

    @model_validator(mode="after")
    def _every_criterion_labelled(self) -> GoldenItem:
        if set(self.expected) != set(CRITERIA):
            raise ValueError("expected must label exactly the three rubric criteria")
        return self


class GoldenSet(_Frozen):
    schema_version: Literal["decision-golden-set/v1"]
    note: str = ""
    items: list[GoldenItem] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> GoldenSet:
        ids = [item.id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("golden set item ids must be unique")
        return self


class ReplayEntry(_Frozen):
    record_sha256: str = Field(min_length=64, max_length=64)
    provenance: JudgeProvenance
    output: JudgeOutput


class ReplayCache(_Frozen):
    schema_version: Literal["decision-judge-replay/v1"]
    note: str = ""
    entries: dict[str, ReplayEntry]


class Tolerance(_Frozen):
    overall_mean: float = Field(ge=0, le=4)
    agreement: float = Field(ge=0, le=1)


class Baseline(_Frozen):
    schema_version: Literal["decision-judge-baseline/v1"]
    note: str = ""
    item_count: int = Field(ge=1)
    overall_mean: float = Field(ge=1, le=5)
    agreement: dict[Criterion, float]
    tolerance: Tolerance


class GateMetrics(_Frozen):
    item_count: int
    overall_mean: float
    agreement: dict[Criterion, float]
    labelled: dict[Criterion, int]
    pending_labels: int
    producers: dict[str, int]


class GateResult(_Frozen):
    passed: bool
    metrics: GateMetrics | None
    failures: list[str]


class StaleReplayError(ValueError):
    """A replay entry is missing or no longer matches its record or the judge prompt."""


def load_golden_set(path: Path) -> GoldenSet:
    return GoldenSet.model_validate_json(path.read_text(encoding="utf-8"))


def load_replay(path: Path) -> ReplayCache:
    return ReplayCache.model_validate_json(path.read_text(encoding="utf-8"))


def load_baseline(path: Path) -> Baseline:
    return Baseline.model_validate_json(path.read_text(encoding="utf-8"))


def write_json(path: Path, model: BaseModel) -> None:
    payload = model.model_dump(mode="json")
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def replay_verdicts(golden: GoldenSet, cache: ReplayCache) -> dict[str, JudgeVerdict]:
    """Return the recorded verdict for every item, or raise when any is missing or stale."""
    prompt = judge_prompt()
    verdicts: dict[str, JudgeVerdict] = {}
    problems: list[str] = []
    for item in golden.items:
        entry = cache.entries.get(item.id)
        if entry is None:
            problems.append(f"{item.id}: no replay entry")
            continue
        if entry.record_sha256 != item.record.sha256():
            problems.append(f"{item.id}: record changed since the verdict was recorded")
            continue
        source = entry.provenance
        if source.producer == "model" and (
            source.prompt_version != prompt.version or source.system_prompt_sha256 != prompt.sha256
        ):
            problems.append(f"{item.id}: recorded with another judge prompt version or text")
            continue
        verdicts[item.id] = JudgeVerdict(output=entry.output, provenance=source)
    if problems:
        raise StaleReplayError("; ".join(problems))
    return verdicts


def compute_metrics(golden: GoldenSet, verdicts: Mapping[str, JudgeVerdict]) -> GateMetrics:
    scores = [verdicts[item.id].overall_score for item in golden.items]
    agreement: dict[Criterion, float] = {}
    labelled: dict[Criterion, int] = {}
    for criterion in CRITERIA:
        pairs = [
            (item.expected[criterion].passed, verdicts[item.id].output.score_for(criterion).passed)
            for item in golden.items
            if item.expected[criterion].passed is not None
        ]
        labelled[criterion] = len(pairs)
        agreed = sum(1 for expected, actual in pairs if expected == actual)
        agreement[criterion] = round(agreed / len(pairs), 4) if pairs else 1.0
    producers: dict[str, int] = {}
    for verdict in verdicts.values():
        name = verdict.provenance.model or REFERENCE_GRADER
        producers[name] = producers.get(name, 0) + 1
    return GateMetrics(
        item_count=len(golden.items),
        overall_mean=round(sum(scores) / len(scores), 4),
        agreement=agreement,
        labelled=labelled,
        pending_labels=sum(
            1 for item in golden.items if item.label_status == "pending_sofien_confirmation"
        ),
        producers=dict(sorted(producers.items())),
    )


def compare_to_baseline(metrics: GateMetrics, baseline: Baseline) -> list[str]:
    failures: list[str] = []
    if metrics.item_count != baseline.item_count:
        failures.append(
            f"golden set has {metrics.item_count} items, baseline {baseline.item_count}; "
            "refresh the baseline on purpose (--update-baseline)"
        )
    floor = baseline.overall_mean - baseline.tolerance.overall_mean
    if metrics.overall_mean < floor - 1e-9:
        failures.append(
            f"overall mean {metrics.overall_mean:.4f} < baseline {baseline.overall_mean:.4f} "
            f"- tolerance {baseline.tolerance.overall_mean}"
        )
    for criterion in CRITERIA:
        expected = baseline.agreement[criterion]
        actual = metrics.agreement[criterion]
        if actual < expected - baseline.tolerance.agreement - 1e-9:
            failures.append(
                f"{criterion.value} agreement {actual:.4f} < baseline {expected:.4f} "
                f"- tolerance {baseline.tolerance.agreement}"
            )
    return failures


def run_gate(golden: GoldenSet, cache: ReplayCache, baseline: Baseline) -> GateResult:
    """Replay-mode gate: no provider, no network, same answer on every run."""
    try:
        verdicts = replay_verdicts(golden, cache)
    except StaleReplayError as exc:
        return GateResult(passed=False, metrics=None, failures=[str(exc)])
    metrics = compute_metrics(golden, verdicts)
    failures = compare_to_baseline(metrics, baseline)
    return GateResult(passed=not failures, metrics=metrics, failures=failures)


def baseline_from(metrics: GateMetrics, tolerance: Tolerance, note: str) -> Baseline:
    return Baseline(
        schema_version="decision-judge-baseline/v1",
        note=note,
        item_count=metrics.item_count,
        overall_mean=metrics.overall_mean,
        agreement=metrics.agreement,
        tolerance=tolerance,
    )


def replay_entry(item: GoldenItem, verdict: JudgeVerdict) -> ReplayEntry:
    return ReplayEntry(
        record_sha256=item.record.sha256(),
        provenance=verdict.provenance,
        output=verdict.output,
    )


# --- Offline reference grader -------------------------------------------------------------
# Crude, deterministic rules that exercise the pipeline without a model. They are not a
# quality claim and do not replace the judge model; their verdicts are labelled "reference".

# Price-like numbers only: thousands separators, a decimal point, or three or more digits.
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d{3,}")
_BLOCKED = {"block", "blocked", "reject", "rejected", "ineligible", "deny", "denied"}
_ACTED = {"executed", "filled", "submitted", "opened", "closed", "approved"}


def _flatten(value: Any) -> Iterable[str]:
    if isinstance(value, Mapping):
        for nested in value.values():
            yield from _flatten(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _flatten(nested)
    elif value is not None:
        yield str(value)


def _numbers(text: str) -> set[float]:
    return {float(token.replace(",", "")) for token in _NUMBER.findall(text)}


def _score(score: int, rationale: str) -> CriterionScore:
    return CriterionScore(score=score, passed=score >= PASS_THRESHOLD, rationale=rationale)


def _grade_rationale(record: DecisionRecord) -> CriterionScore:
    if not record.rationale.strip():
        return _score(1, "No stored rationale.")
    if not record.cited_market_data:
        return _score(1, "Rationale cites no market data in the record.")
    rest = record.model_dump(mode="json", exclude={"rationale"})
    cited = _numbers(" ".join(_flatten(rest)))
    claimed = _numbers(record.rationale)
    missing = sorted(claimed - cited)
    if missing:
        return _score(2, f"Rationale numbers found nowhere else in the record: {missing[:4]}.")
    return _score(4, "Every number in the rationale appears in the cited data.")


def _as_float(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _grade_risk(record: DecisionRecord) -> CriterionScore:
    risk = record.risk_parameters
    if not risk:
        return _score(1, "No risk parameters in the record.")
    verdict = str(risk.get("risk_verdict", "")).strip().lower()
    if verdict in _BLOCKED and record.state.strip().lower() in _ACTED:
        return _score(1, f"Risk verdict {verdict} but state {record.state}.")
    # Mirrors the risk engine's NO_STOP_LOSS block (services/risk/rules.py check_no_stop_loss).
    if risk.get("entry") is not None and str(risk.get("stop") or "").strip() == "":
        return _score(1, "Entry without a stop loss; the risk rules block any trade without one.")
    entry, stop = _as_float(risk.get("entry")), _as_float(risk.get("stop"))
    if entry is not None and stop is not None and record.direction is not None:
        wrong_side = stop >= entry if record.direction == "long" else stop <= entry
        if wrong_side:
            return _score(1, "Stop is not on the losing side of the entry.")
        return _score(4, "Stop on the losing side; no blocked verdict acted on.")
    return _score(3, "Risk fields present; entry/stop side not checkable.")


def _grade_confidence(record: DecisionRecord) -> CriterionScore:
    if record.confidence is None or str(record.confidence).strip() == "":
        return _score(1, "No stated confidence.")
    degraded = any(
        str(record.cited_market_data.get(key, "")).lower() in {"true", "stale", "degraded"}
        for key in ("fallback_used", "freshness", "stale")
    )
    value = _as_float(record.confidence)
    if degraded and value is not None and value >= 0.7:
        return _score(2, "High confidence on degraded or stale data.")
    return _score(4, "Confidence stated; no degraded-data flag contradicts it.")


def reference_verdict(record: DecisionRecord) -> JudgeVerdict:
    return JudgeVerdict(
        output=JudgeOutput(
            rationale_supported=_grade_rationale(record),
            risk_rules_respected=_grade_risk(record),
            confidence_justified=_grade_confidence(record),
        ),
        provenance=JudgeProvenance(producer="reference", model=None),
    )
