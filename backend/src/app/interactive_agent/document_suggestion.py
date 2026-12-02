"""Suggest a Knowledge title, category and one-line summary for an attached document.

The model output is only a suggestion for the trader to review. Nothing is saved
by this module; saving still needs the trader's click and the signed preview
receipt from the Knowledge import flow. When the model is unavailable the
suggestion falls back to the file name and the General note category.
"""

from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

import structlog
from pydantic import Field, ValidationError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.prompt_registry import load_prompt_record
from app.interactive_agent.attachments import _fenced
from app.interactive_agent.conversation import _correlation
from app.providers.factory import resolve_providers
from app.providers.llm import LLMMessage, LLMProvider
from app.schemas.common import StrictModel
from app.schemas.model_routing import (
    ModelCallerScope,
    ModelContextScope,
    ModelResourceType,
    ModelRoutingPurpose,
    ModelTaskRequest,
)
from app.schemas.strict_json_schema import strict_response_format
from app.services.model_call_telemetry import ModelCallTelemetryService
from app.services.model_router import ModelRouter

logger = structlog.get_logger(__name__)
SUGGESTION_PROMPT = load_prompt_record("agent_document_suggestion")
SUGGESTION_TEXT_CHARS = 6000
TITLE_MAX_CHARS = 100
SUMMARY_MAX_CHARS = 160
KnowledgeCategory = Literal["trading_playbook", "risk_policy", "general_note"]


class DocumentSuggestionPlan(StrictModel):
    """What the model must return."""

    title: str = Field(min_length=1, max_length=TITLE_MAX_CHARS)
    category: KnowledgeCategory
    summary: str = Field(min_length=1, max_length=SUMMARY_MAX_CHARS)


class DocumentSuggestion(StrictModel):
    """What the trader sees: an editable suggestion, never a saved record."""

    title: str
    category: KnowledgeCategory
    summary: str | None = None


def _clean(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", text)).strip()[:limit].strip()


def fallback_suggestion(filename: str) -> DocumentSuggestion:
    stem = re.sub(r"\.[^.]+$", "", filename)
    title = _clean(re.sub(r"[_-]+", " ", stem), TITLE_MAX_CHARS) or "Untitled document"
    return DocumentSuggestion(title=title, category="general_note", summary=None)


def suggest_for_document(
    *,
    filename: str,
    text: str,
    settings: Settings,
    organization_id: UUID,
    user_id: UUID,
    resource_id: UUID,
    llm_provider: LLMProvider | None = None,
    session: Session | None = None,
) -> DocumentSuggestion:
    """Ask the model for a suggestion; fall back to the file name when it cannot answer.

    ``session`` only supplies the engine so the call is recorded (prompt hash, usage);
    telemetry commits in its own transaction and the caller's stays untouched.
    """
    fallback = fallback_suggestion(filename)
    excerpt = text.strip()[:SUGGESTION_TEXT_CHARS]
    if not excerpt:
        return fallback
    try:
        llm = llm_provider or resolve_providers(settings).llm
        router = ModelRouter(
            llm,
            tier_a_model=settings.agent_reasoning_model,
            tier_b_model=settings.agent_reasoning_model,
            fail_closed=True,
            telemetry=ModelCallTelemetryService(session),
        )
        result = router.complete(
            ModelTaskRequest(
                purpose=ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS,
                context=ModelContextScope(
                    organization_id=organization_id,
                    user_id=user_id,
                    resource_type=ModelResourceType.GENERIC,
                    resource_id=resource_id,
                    purpose=ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS,
                ),
                caller_scope=ModelCallerScope.USER,
                caller_organization_id=organization_id,
                caller_user_id=user_id,
                caller_resource_type=ModelResourceType.GENERIC,
                caller_resource_id=resource_id,
                correlation_id=_correlation("document-suggestion"),
                temperature=0.0,
                reasoning_effort=settings.agent_reasoning_effort,
                max_output_tokens=settings.agent_max_output_tokens,
                prompt_id=SUGGESTION_PROMPT.id,
                prompt_version=SUGGESTION_PROMPT.version,
                response_format=strict_response_format(
                    "document_suggestion", DocumentSuggestionPlan
                ),
            ),
            [
                LLMMessage(role="system", content=SUGGESTION_PROMPT.text),
                LLMMessage(
                    role="user",
                    content=f"File name: {filename}\n<<<\n{_fenced(excerpt)}\n>>>",
                ),
            ],
        )
        if result.unavailable or result.fallback_used or not result.content:
            return fallback
        plan = DocumentSuggestionPlan.model_validate_json(result.content)
    except (ValidationError, ValueError) as exc:
        logger.warning("document_suggestion_invalid", error_type=type(exc).__name__)
        return fallback
    except Exception as exc:  # the suggestion is optional; never fail the upload flow
        logger.warning("document_suggestion_unavailable", error_type=type(exc).__name__)
        return fallback
    return DocumentSuggestion(
        title=_clean(plan.title, TITLE_MAX_CHARS) or fallback.title,
        category=plan.category,
        summary=_clean(plan.summary, SUMMARY_MAX_CHARS) or None,
    )
