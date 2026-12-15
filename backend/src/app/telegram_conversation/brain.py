"""The brain: one fast-tier model call that reads the owner's message in context.

It returns a structured decision (execute / ask / answer / chat). Its answer is a
proposal only: ``intents`` checks every field against the owner's own words and
builds typed objects. Anything that does not parse, names an unknown intent or
carries invalid arguments does nothing. The system prompt is
``backend/prompts/telegram_conversation.txt`` with the registered intents
rendered into it; ``ModelRouter`` records the SHA-256 of the exact text sent.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord, load_prompt_record, prompt_sha256
from app.telegram_conversation.registry import IntentRegistry
from app.telegram_conversation.state import Pending, Turn

logger = structlog.get_logger(__name__)

PROMPT_NAME = "telegram_conversation"
_PLACEHOLDER = "{{INTENTS}}"
_MAX_REPLY = 700
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


MAX_STEPS = 4


class BrainStep(BaseModel):
    """One intent of a multi-step message: the same two fields as a single decision."""

    model_config = ConfigDict(extra="forbid")

    intent: str = Field(max_length=40)
    args_json: str | None = Field(max_length=1500)


class BrainDecision(BaseModel):
    """What the model must return (strict JSON schema)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["execute", "ask", "answer", "chat"]
    intent: str | None = Field(max_length=40)
    args_json: str | None = Field(max_length=1500)
    reply: str | None = Field(max_length=_MAX_REPLY)
    # Two or more intents from one message, in the order the owner said them (action
    # "execute", intent and args_json null). Null for a single intent.
    steps: list[BrainStep] | None = Field(default=None, max_length=MAX_STEPS)


@dataclass(frozen=True, slots=True)
class BrainRead:
    decision: BrainDecision | None  # None: unavailable or unreadable
    prompt: PromptRecord


Completer = Callable[[str, str, PromptRecord, str], str | None]
"""(system text, user text, prompt record, correlation id) -> the model's JSON, or None."""


def render_prompt(registry: IntentRegistry) -> PromptRecord:
    """The prompt record with the registered intents written in (the exact text sent)."""

    base = load_prompt_record(PROMPT_NAME)
    text = base.text.replace(_PLACEHOLDER, registry.render())
    return PromptRecord(id=base.id, version=base.version, text=text, sha256=prompt_sha256(text))


def user_payload(
    *,
    message: str,
    turns: Sequence[Turn],
    pending: Pending | None,
    snapshot: dict[str, Any],
    coins: frozenset[str],
) -> str:
    return json.dumps(
        {
            "message": message,
            "pending_question": None
            if pending is None
            else {"intent": pending.intent, "args": pending.args, "question": pending.question},
            "recent_turns": [{"role": t.role, "text": t.text} for t in turns],
            "snapshot": snapshot,
            "coins": sorted(coins),
        },
        ensure_ascii=False,
        default=str,
    )


class ConversationBrain:
    def __init__(self, registry: IntentRegistry, *, complete: Completer) -> None:
        self._registry = registry
        self._complete = complete
        self._prompt = render_prompt(registry)

    @property
    def prompt(self) -> PromptRecord:
        return self._prompt

    def decide(self, user_text: str) -> BrainRead:
        correlation = f"telegram-conversation:{uuid.uuid4().hex[:16]}"
        try:
            raw = self._complete(self._prompt.text, user_text, self._prompt, correlation)
        except Exception as exc:
            logger.warning("telegram_conversation_brain_failed", error_type=type(exc).__name__)
            raw = None
        if not raw:
            return BrainRead(None, self._prompt)
        try:
            return BrainRead(BrainDecision.model_validate_json(raw), self._prompt)
        except ValidationError:
            logger.info("telegram_conversation_brain_unreadable")
            return BrainRead(None, self._prompt)


def ungrounded_numbers(reply: str, *sources: str) -> bool:
    """True when ``reply`` states a number that none of ``sources`` contains.

    Every number counts, small ones too (a percent, a risk amount, a count): under 100 it
    must equal a source number exactly; from three digits up a number within half a percent
    of a source number counts as backed ("about 1,500").
    """

    known: list[Decimal] = []
    for source in sources:
        for token in _NUMBER.findall(source):
            try:
                known.append(Decimal(token.replace(",", "")))
            except InvalidOperation:
                continue
    for token in _NUMBER.findall(reply):
        digits = re.sub(r"\D", "", token)
        try:
            value = Decimal(token.replace(",", "").rstrip("."))
        except InvalidOperation:
            continue
        loose = len(digits.lstrip("0")) >= 3
        if not any(
            value == k or (loose and k != 0 and abs(value - k) / abs(k) <= Decimal("0.005"))
            for k in known
        ):
            return True
    return False


def router_completer(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Completer:
    """The fast tier (``LLM_TIER_B_MODEL``) through ``ModelRouter`` with telemetry
    (prompt id, version and the SHA-256 of the exact system text)."""

    def complete(system: str, user: str, prompt: PromptRecord, correlation: str) -> str | None:
        from app.providers.factory import resolve_providers
        from app.providers.llm import LLMMessage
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

        purpose = ModelRoutingPurpose.INTENT_CLASSIFICATION  # tier B
        with session_factory() as session:
            router = ModelRouter.from_settings(
                resolve_providers(settings).llm,
                settings,
                telemetry=ModelCallTelemetryService(session),
            )
            result = router.complete(
                ModelTaskRequest(
                    purpose=purpose,
                    context=ModelContextScope(
                        organization_id=organization_id,
                        user_id=user_id,
                        resource_type=ModelResourceType.GENERIC,
                        purpose=purpose,
                    ),
                    caller_scope=ModelCallerScope.USER,
                    caller_organization_id=organization_id,
                    caller_user_id=user_id,
                    caller_resource_type=ModelResourceType.GENERIC,
                    correlation_id=correlation,
                    temperature=0.0,
                    prompt_id=prompt.id,
                    prompt_version=prompt.version,
                    response_format=strict_response_format(PROMPT_NAME, BrainDecision),
                ),
                [
                    LLMMessage(role="system", content=system),
                    LLMMessage(role="user", content=user),
                ],
            )
        if result.unavailable or not result.content.strip():
            return None
        return result.content

    return complete
