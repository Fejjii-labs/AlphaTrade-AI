"""Draft the precise, testable rule of an owner's idea with one routed model call.

The draft is a proposal the owner reviews and edits; nothing is queued until he confirms it.
The call goes through ``ModelRouter.from_settings`` (models come from ``Settings`` only) with the
versioned prompt ``research_idea_draft``, so its id, version and the SHA-256 of the exact system
text are recorded on the call attempt. Any failure returns ``None``: the idea then stays a draft
that "needs writing" and the owner writes the rule by hand.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.prompt_registry import load_prompt_record
from app.interactive_agent.attachments import _fenced
from app.providers.factory import resolve_providers
from app.providers.llm import LLMMessage, LLMProvider
from app.schemas.model_routing import (
    ModelCallerScope,
    ModelContextScope,
    ModelResourceType,
    ModelRoutingPurpose,
    ModelTaskRequest,
)
from app.schemas.research_ideas import IdeaRule
from app.schemas.strict_json_schema import strict_response_format
from app.services.model_call_telemetry import ModelCallTelemetryService
from app.services.model_router import ModelRouter

logger = structlog.get_logger(__name__)
DRAFT_PROMPT = load_prompt_record("research_idea_draft")
_PURPOSE = ModelRoutingPurpose.STRATEGY_REVIEW
_FAMILY_WORDS = {"nested": "Nested", "dline": "D-line", "sfp": "SFP", "all": "all families"}


@dataclass(frozen=True)
class IdeaScope:
    text: str
    family: str
    coins: Sequence[str]
    timeframe: str | None
    examples: Sequence[dict[str, Any]]


@dataclass(frozen=True)
class DraftResult:
    rule: IdeaRule
    model: str
    prompt_id: str
    prompt_version: int


def draft_message(scope: IdeaScope) -> str:
    """The user message: the owner's scope as labelled lines, his own words fenced."""
    lines = [
        f"Strategy family: {_FAMILY_WORDS.get(scope.family, scope.family)}",
        f"Coins: {', '.join(scope.coins) if scope.coins else 'all coins on the watchlist'}",
        f"Timeframe: {scope.timeframe or 'any'}",
        "",
        "The owner's idea:",
        f"<<<\n{_fenced(scope.text)}\n>>>",
    ]
    if scope.examples:
        lines += ["", "Example setups from the owner's Day review:"]
        for example in scope.examples:
            family = _FAMILY_WORDS.get(str(example.get("family")), str(example.get("family")))
            lines.append(
                f"- {example.get('day')} {example.get('symbol')} {example.get('timeframe')} "
                f"{family}: <<<{_fenced(str(example.get('description', '')))}>>>"
            )
    return "\n".join(lines)


def draft_rule(
    scope: IdeaScope,
    *,
    settings: Settings,
    session: Session,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    idea_id: uuid.UUID,
    llm_provider: LLMProvider | None = None,
) -> DraftResult | None:
    """Ask the model for the precise rule. ``None`` when it cannot give a usable one.

    ``session`` only supplies the engine for the call record; telemetry commits in its own
    transaction and the caller's stays untouched.
    """
    try:
        llm = llm_provider or resolve_providers(settings).llm
        router = ModelRouter.from_settings(
            llm, settings, telemetry=ModelCallTelemetryService(session)
        )
        result = router.complete(
            ModelTaskRequest(
                purpose=_PURPOSE,
                context=ModelContextScope(
                    organization_id=organization_id,
                    user_id=user_id,
                    resource_type=ModelResourceType.GENERIC,
                    resource_id=idea_id,
                    purpose=_PURPOSE,
                ),
                caller_scope=ModelCallerScope.USER,
                caller_organization_id=organization_id,
                caller_user_id=user_id,
                caller_resource_type=ModelResourceType.GENERIC,
                caller_resource_id=idea_id,
                correlation_id=f"research-idea:{idea_id}:{uuid.uuid4().hex[:12]}",
                temperature=0.0,
                prompt_id=DRAFT_PROMPT.id,
                prompt_version=DRAFT_PROMPT.version,
                response_format=strict_response_format("research_idea_rule", IdeaRule),
            ),
            [
                LLMMessage(role="system", content=DRAFT_PROMPT.text),
                LLMMessage(role="user", content=draft_message(scope)),
            ],
        )
        if result.unavailable or not result.content.strip():
            logger.info("research_idea_draft_unavailable", reason=result.failure_category.value)
            return None
        rule = IdeaRule.model_validate_json(result.content)
    except (ValidationError, ValueError) as exc:
        logger.warning("research_idea_draft_invalid", error_type=type(exc).__name__)
        return None
    except Exception as exc:  # the draft is optional; the owner can write the rule by hand
        logger.warning("research_idea_draft_failed", error_type=type(exc).__name__)
        return None
    return DraftResult(
        rule=rule,
        model=result.resolved_model or "",
        prompt_id=DRAFT_PROMPT.id,
        prompt_version=DRAFT_PROMPT.version,
    )
