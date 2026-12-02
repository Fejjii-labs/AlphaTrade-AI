"""End-of-conversation memory proposals. Model output is only a suggestion for review."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.prompt_registry import load_prompt_record
from app.interactive_agent.conversation import _correlation
from app.providers.factory import resolve_providers
from app.providers.llm import LLMMessage, LLMProvider
from app.schemas.agent import ConversationTurn
from app.schemas.agent_memory import MemoryNote, MemoryProposalPlan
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

PROPOSAL_PROMPT = load_prompt_record("agent_memory_proposal")
TRANSCRIPT_TURNS = 30
TRANSCRIPT_BUDGET = 12000
_ASSISTANT_TURN_LIMIT = 600
_USER_TURN_LIMIT = 1500


class MemoryProposalUnavailableError(Exception):
    pass


def transcript_payload(turns: list[ConversationTurn], existing: list[MemoryNote]) -> str:
    """Bounded transcript, newest turns kept; assistant evidence dumps are clipped."""
    lines: list[str] = []
    used = 0
    for turn in reversed(turns[-TRANSCRIPT_TURNS:]):
        limit = _USER_TURN_LIMIT if turn.role == "user" else _ASSISTANT_TURN_LIMIT
        line = f"{turn.role}: {turn.content.strip()[:limit]}"
        if used + len(line) > TRANSCRIPT_BUDGET:
            break
        lines.append(line)
        used += len(line)
    return json.dumps(
        {
            "conversation": list(reversed(lines)),
            "existing_notes": [note.text for note in existing],
        },
        ensure_ascii=False,
    )


class MemoryProposer:
    def __init__(
        self,
        settings: Settings,
        *,
        llm_provider: LLMProvider | None = None,
        session: Session | None = None,
    ) -> None:
        self._settings = settings
        self._llm_provider = llm_provider
        # Only supplies the engine: telemetry writes in its own short transaction, so no
        # transaction of the caller stays open while the model runs (audit M-1).
        self._session = session
        self.last_usage: dict[str, Any] = {}

    def propose(
        self, *, organization_id: UUID, user_id: UUID, conversation_id: UUID, payload: str
    ) -> MemoryProposalPlan:
        llm = self._llm_provider or resolve_providers(self._settings).llm
        router = ModelRouter(
            llm,
            tier_a_model=self._settings.agent_reasoning_model,
            tier_b_model=self._settings.agent_reasoning_model,
            fail_closed=True,
            telemetry=ModelCallTelemetryService(self._session),
        )
        result = router.complete(
            ModelTaskRequest(
                purpose=ModelRoutingPurpose.LESSON_SYNTHESIS,
                context=ModelContextScope(
                    organization_id=organization_id,
                    user_id=user_id,
                    resource_type=ModelResourceType.CONVERSATION,
                    resource_id=conversation_id,
                    purpose=ModelRoutingPurpose.LESSON_SYNTHESIS,
                ),
                caller_scope=ModelCallerScope.USER,
                caller_organization_id=organization_id,
                caller_user_id=user_id,
                caller_resource_type=ModelResourceType.CONVERSATION,
                caller_resource_id=conversation_id,
                correlation_id=_correlation("memory"),
                reasoning_effort=self._settings.agent_reasoning_effort,
                max_output_tokens=self._settings.agent_max_output_tokens,
                prompt_id=PROPOSAL_PROMPT.id,
                prompt_version=PROPOSAL_PROMPT.version,
                response_format=strict_response_format("agent_memory", MemoryProposalPlan),
            ),
            [
                LLMMessage(role="system", content=PROPOSAL_PROMPT.text),
                LLMMessage(role="user", content=payload),
            ],
        )
        self.last_usage = {
            "model": result.resolved_model,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "unavailable": result.unavailable,
        }
        if result.unavailable or result.fallback_used or not result.content:
            raise MemoryProposalUnavailableError("Memory proposal model is unavailable.")
        return MemoryProposalPlan.model_validate_json(result.content)
