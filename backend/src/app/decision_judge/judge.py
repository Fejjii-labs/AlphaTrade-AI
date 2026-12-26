"""Rubric grading of one stored trade decision record by a judge model.

The judge reads a decision record (stored rationale, cited market data, risk parameters,
confidence) and scores three criteria from 1 to 5. The call goes through ``ModelRouter`` with
the versioned prompt ``decision_record_judge``, so each attempt records ``prompt_id``,
``prompt_version`` and the SHA-256 of the exact system text sent. The judge model comes from
``Settings.judge_model`` only. The router is built fail-closed: a provider failure returns no
verdict instead of a deterministic stand-in. The judge never changes a record or a trade.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord, load_prompt_record
from app.providers.llm import LLMMessage, LLMProvider
from app.schemas.model_routing import (
    ModelCallerScope,
    ModelContextScope,
    ModelRoutingPurpose,
    ModelTaskRequest,
)
from app.schemas.strict_json_schema import strict_response_format
from app.services.model_call_telemetry import ModelCallTelemetryService
from app.services.model_router import ModelRouter

JUDGE_PROMPT_NAME = "decision_record_judge"
PASS_THRESHOLD = 3
_PURPOSE = ModelRoutingPurpose.EVIDENCE_EXPLANATION


class Criterion(StrEnum):
    RATIONALE_SUPPORTED = "rationale_supported"
    RISK_RULES_RESPECTED = "risk_rules_respected"
    CONFIDENCE_JUSTIFIED = "confidence_justified"


CRITERIA: tuple[Criterion, ...] = tuple(Criterion)


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DecisionRecord(_Frozen):
    """The fields of one stored decision the judge sees. Values are copied, never inferred."""

    kind: Literal["assessment", "candidate", "eligibility_risk", "trade_plan", "backtest_trade"]
    symbol: str = Field(min_length=1, max_length=40)
    timeframe: str | None = Field(default=None, max_length=20)
    direction: Literal["long", "short"] | None = None
    decided_at: str | None = Field(default=None, max_length=40)
    state: str = Field(min_length=1, max_length=80)
    rationale: str = Field(max_length=4000)
    cited_market_data: dict[str, Any] = Field(default_factory=dict)
    risk_parameters: dict[str, Any] = Field(default_factory=dict)
    confidence: str | float | None = None

    def sha256(self) -> str:
        """Hash of the canonical JSON; replay entries are bound to it."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CriterionScore(_Frozen):
    score: int = Field(ge=1, le=5)
    passed: bool
    rationale: str = Field(min_length=1, max_length=600)

    @model_validator(mode="after")
    def _pass_matches_score(self) -> CriterionScore:
        if self.passed != (self.score >= PASS_THRESHOLD):
            raise ValueError(f"passed must be true exactly when score >= {PASS_THRESHOLD}")
        return self


class JudgeOutput(_Frozen):
    """The structured object the judge model returns (strict JSON schema)."""

    rationale_supported: CriterionScore
    risk_rules_respected: CriterionScore
    confidence_justified: CriterionScore

    def score_for(self, criterion: Criterion) -> CriterionScore:
        score: CriterionScore = getattr(self, criterion.value)
        return score


class JudgeProvenance(_Frozen):
    """Who produced a verdict. ``reference`` is the offline grader, never a model."""

    producer: Literal["model", "reference"]
    model: str | None = None
    prompt_id: str | None = None
    prompt_version: int | None = None
    system_prompt_sha256: str | None = Field(default=None, min_length=64, max_length=64)


class JudgeVerdict(_Frozen):
    output: JudgeOutput
    provenance: JudgeProvenance

    @property
    def overall_score(self) -> float:
        """Mean of the criterion scores, computed in code (the model never supplies it)."""
        return sum(self.output.score_for(c).score for c in CRITERIA) / len(CRITERIA)

    @property
    def overall_passed(self) -> bool:
        return all(self.output.score_for(c).passed for c in CRITERIA)


class JudgeOutputError(ValueError):
    """The judge reply was not a valid rubric object; it never becomes a verdict."""


class JudgeUnavailableError(RuntimeError):
    """The judge model could not be reached or returned nothing (fail closed)."""


def parse_judge_output(content: str) -> JudgeOutput:
    """Validate the raw reply. Invalid JSON, missing criteria or bad scores are rejected."""
    try:
        return JudgeOutput.model_validate_json(content)
    except ValidationError as exc:
        raise JudgeOutputError(f"invalid judge output: {exc.error_count()} error(s)") from exc


def judge_prompt() -> PromptRecord:
    return load_prompt_record(JUDGE_PROMPT_NAME)


def judge_user_message(record: DecisionRecord) -> str:
    body = json.dumps(record.model_dump(mode="json"), sort_keys=True, indent=1)
    return f"Decision record:\n<<<\n{body}\n>>>"


def judge_response_format() -> dict[str, Any]:
    return strict_response_format(JUDGE_PROMPT_NAME, JudgeOutput)


class DecisionJudge:
    """One routed judge call per record; Tier A and B both resolve to ``judge_model``."""

    def __init__(
        self,
        llm: LLMProvider,
        settings: Settings,
        telemetry: ModelCallTelemetryService | None = None,
    ) -> None:
        self._model = settings.judge_model
        self._router = ModelRouter(
            llm,
            tier_a_model=settings.judge_model,
            tier_b_model=settings.judge_model,
            policy_version=settings.model_router_policy_version,
            fail_closed=True,
            telemetry=telemetry,
            tier_a_timeout_seconds=settings.llm_tier_a_timeout_seconds,
            max_completion_tokens=settings.llm_max_completion_tokens,
        )
        self._prompt = judge_prompt()

    def judge(self, record: DecisionRecord, *, correlation_id: str | None = None) -> JudgeVerdict:
        result = self._router.complete(
            ModelTaskRequest(
                purpose=_PURPOSE,
                context=ModelContextScope(purpose=_PURPOSE),
                caller_scope=ModelCallerScope.TRUSTED_SYSTEM,
                correlation_id=correlation_id or f"decision-judge:{uuid.uuid4().hex[:12]}",
                temperature=0.0,
                prompt_id=self._prompt.id,
                prompt_version=self._prompt.version,
                response_format=judge_response_format(),
            ),
            [
                LLMMessage(role="system", content=self._prompt.text),
                LLMMessage(role="user", content=judge_user_message(record)),
            ],
        )
        if result.unavailable or not result.content.strip():
            raise JudgeUnavailableError(result.failure_category.value)
        output = parse_judge_output(result.content)
        if record.confidence is None or not str(record.confidence).strip():
            output = output.model_copy(
                update={
                    "confidence_justified": CriterionScore(
                        score=1, passed=False, rationale="No stated confidence."
                    )
                }
            )
        sent_sha = next(
            (row.system_prompt_sha256 for row in reversed(result.attempts) if row.success),
            None,
        )
        return JudgeVerdict(
            output=output,
            provenance=JudgeProvenance(
                producer="model",
                model=result.resolved_model or self._model,
                prompt_id=self._prompt.id,
                prompt_version=self._prompt.version,
                system_prompt_sha256=sent_sha,
            ),
        )
