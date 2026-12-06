"""LLM fallback for instruction-shaped messages the grammar could not read (phase 3).

Only a message the deterministic parser claimed (side + listed coin + number)
but could not read reaches this. The model (tier B, ``LLM_TIER_B_MODEL``, via
``ModelRouter`` with the versioned prompt ``telegram_trade_instruction``; the
router records the prompt id, version and SHA-256 of the exact system text) fills
a strict JSON schema. Its answer is then written back as the bot's own grammar
and parsed by the same deterministic parser, so validation, the coin list and
every risk rule apply unchanged. Every price it returns must appear in the
owner's message, or nothing is armed.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord, load_prompt_record
from app.telegram_trade_instructions.contracts import NeedsInput, ParseOutcome, TradeInstruction
from app.telegram_trade_instructions.parser import parse

logger = structlog.get_logger(__name__)

PROMPT_NAME = "telegram_trade_instruction"


class LlmInstruction(BaseModel):
    """What the model must return (strict JSON schema)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["trade", "missing"]
    missing: str | None = Field(max_length=40)
    side: Literal["long", "short"] | None
    coin: str | None = Field(max_length=12)
    entry: Literal["now", "level"] | None
    level: str | None = Field(max_length=24)
    stop: str | None = Field(max_length=24)
    targets: list[str] = Field(max_length=3)
    risk_r: str | None = Field(max_length=12)
    risk_usd: str | None = Field(max_length=12)
    expiry_minutes: int | None = Field(ge=1, le=10080)
    volume_slows: bool
    no_spike: bool
    close_timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"] | None
    close_direction: Literal["above", "below"] | None
    instant: bool


@dataclass(frozen=True, slots=True)
class LlmRead:
    outcome: ParseOutcome
    prompt: PromptRecord
    grammar_text: str | None


Completer = Callable[[str, PromptRecord, str], str | None]
"""(message, prompt, correlation id) -> the model's JSON text, or None when unavailable."""


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?k?", re.IGNORECASE)


def message_numbers(text: str) -> set[Decimal]:
    """Every number written in the message (``98,500``, ``98.5k``)."""

    values: set[Decimal] = set()
    for token in _NUMBER.findall(text):
        raw = token.replace(",", "").lower()
        multiplier = Decimal(1000) if raw.endswith("k") else Decimal(1)
        try:
            values.add((Decimal(raw.rstrip("k")) * multiplier).normalize())
        except InvalidOperation:
            continue
    return values


def to_grammar(answer: LlmInstruction, *, message: str) -> str | NeedsInput:
    """The bot's own grammar for the model's answer, or what is missing."""

    if answer.kind == "missing":
        missing = (answer.missing or "unreadable").strip().lower()[:20]
        detail = (
            "A stop is required. Add 'sl <price>'."
            if missing == "stop"
            else "I couldn't read a single clear trade in that message."
        )
        return NeedsInput(missing, detail)
    if answer.side is None or answer.coin is None or answer.entry is None or answer.stop is None:
        return NeedsInput("unreadable", "I couldn't read a single clear trade in that message.")
    numbers = message_numbers(message)
    prices = [answer.stop, *answer.targets] + ([answer.level] if answer.entry == "level" else [])
    for price in prices:
        try:
            value = Decimal(str(price).replace(",", "")).normalize()
        except InvalidOperation:
            return NeedsInput("unreadable", "I couldn't read the prices in that message.")
        if value not in numbers:
            # Never trade a price the owner did not write.
            return NeedsInput("unreadable", "I couldn't match the prices to your message.")
    parts = [answer.side, answer.coin.lower()]
    parts.append("now" if answer.entry == "now" else f"@ {answer.level}")
    parts.append(f"sl {answer.stop}")
    if answer.targets:
        parts.append("tp " + " ".join(answer.targets))
    if answer.risk_r:
        parts.append(f"risk {answer.risk_r}r")
    elif answer.risk_usd:
        parts.append(f"risk ${answer.risk_usd}")
    if answer.expiry_minutes:
        minutes = answer.expiry_minutes
        # Whole hours when it is long: the grammar takes at most three digits.
        parts.append(f"exp {minutes}m" if minutes < 60 else f"exp {minutes // 60}h")
    if answer.instant:
        parts.append("instant")
    if answer.volume_slows:
        parts.append("if vol slows")
    if answer.no_spike:
        parts.append("no pump")
    if answer.close_timeframe and answer.close_direction:
        parts.append(f"on {answer.close_timeframe} close {answer.close_direction}")
    return " ".join(parts)


class LlmInstructionReader:
    def __init__(self, settings: Settings, *, complete: Completer) -> None:
        self._settings = settings
        self._complete = complete

    def read(self, text: str, *, coins: frozenset[str]) -> LlmRead:
        prompt = load_prompt_record(PROMPT_NAME)
        correlation = f"telegram-instruction:{uuid.uuid4().hex[:16]}"
        try:
            raw = self._complete(text, prompt, correlation)
        except Exception as exc:
            logger.warning("telegram_instruction_llm_failed", error_type=type(exc).__name__)
            raw = None
        if not raw:
            return LlmRead(
                NeedsInput("unreadable", "I couldn't read that instruction."), prompt, None
            )
        try:
            answer = LlmInstruction.model_validate_json(raw)
        except ValidationError:
            return LlmRead(
                NeedsInput("unreadable", "I couldn't read that instruction."), prompt, None
            )
        grammar = to_grammar(answer, message=text)
        if isinstance(grammar, NeedsInput):
            return LlmRead(grammar, prompt, None)
        outcome = parse(grammar, coins)
        if not isinstance(outcome, (NeedsInput, TradeInstruction)):
            outcome = NeedsInput("unreadable", "I couldn't read that instruction.")
        return LlmRead(outcome, prompt, grammar)


def router_completer(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Completer:
    """Tier B through ``ModelRouter`` with telemetry (prompt id, version and SHA-256)."""

    def complete(message: str, prompt: PromptRecord, correlation: str) -> str | None:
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
                    response_format=strict_response_format(
                        "telegram_trade_instruction", LlmInstruction
                    ),
                ),
                [
                    LLMMessage(role="system", content=prompt.text),
                    LLMMessage(role="user", content=message),
                ],
            )
        if result.unavailable or not result.content.strip():
            return None
        return result.content

    return complete
