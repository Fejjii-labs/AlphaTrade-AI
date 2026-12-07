"""LLM fallback for instruction-shaped messages the grammar could not read (phase 3).

Only a message the deterministic parser claimed (side + listed coin + number)
but could not read, and that reads as an order rather than a question or a
thought (``imperative``), reaches this; anything else goes to the chat agent.
The model (tier B, ``LLM_TIER_B_MODEL``, via ``ModelRouter`` with the versioned
prompt ``telegram_trade_instruction``; the router records the prompt id, version
and SHA-256 of the exact system text) fills a strict JSON schema.

Its answer is never spliced into text. ``to_instruction`` checks every field on
its own and builds the structured instruction directly: the side must be the
one the message names, the coin must be on the allowed list and written in the
message, every price and risk number must be a plain decimal the owner wrote,
and a market entry needs a "now" word in the message. Anything else arms
nothing. Validation and every risk rule then apply unchanged.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord, load_prompt_record
from app.telegram_trade_instructions.contracts import (
    Conditions,
    EntryKind,
    ExpirySpec,
    NeedsInput,
    ParseOutcome,
    RiskKind,
    RiskSpec,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.market_conditions import (
    LlmMarketCondition,
    MarketCondition,
    condition_from_llm,
)
from app.telegram_trade_instructions.parser import (
    claims,
    message_coins,
    message_sides,
    normalized,
)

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
    data_conditions: list[LlmMarketCondition] = Field(default_factory=list, max_length=4)


@dataclass(frozen=True, slots=True)
class LlmRead:
    outcome: ParseOutcome
    prompt: PromptRecord


Completer = Callable[[str, PromptRecord, str], str | None]
"""(message, prompt, correlation id) -> the model's JSON text, or None when unavailable."""


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?k?", re.IGNORECASE)
# A price or risk value from the model: digits with an optional fraction, or
# comma-grouped thousands. Nothing else (no signs, exponents, words or units).
_PLAIN_DECIMAL = re.compile(r"^\d{1,12}(?:\.\d{1,12})?$")
_GROUPED_DECIMAL = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d{1,12})?$")
_NOW_WORDS = re.compile(r"(?<!\w)(?:now|market|mkt)(?!\w)", re.IGNORECASE)
# Questions, opinions and thoughts about a trade are chat, not orders.
_NOT_AN_ORDER = re.compile(
    r"\?|(?<!\w)(?:should|would|could|might|maybe|perhaps|think|thinking|thoughts|"
    r"wonder|wondering|opinion|idea|what|why|how|worth|considering|planning)(?!\w)",
    re.IGNORECASE,
)
_UNREADABLE = "I couldn't read a single clear trade in that message."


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


def imperative(text: str, coins: frozenset[str]) -> bool:
    """An order: one side, a listed coin and a price, and no question or musing."""

    return claims(text, coins) and _NOT_AN_ORDER.search(text) is None


def _decimal(value: str | None, numbers: set[Decimal]) -> Decimal | None:
    """A positive plain decimal the owner wrote in the message, else None."""

    if value is None:
        return None
    text = value.strip()
    if _GROUPED_DECIMAL.match(text):
        text = text.replace(",", "")
    if not _PLAIN_DECIMAL.match(text):
        return None
    number = Decimal(text)
    if number <= 0 or number.normalize() not in numbers:
        return None
    return number


def to_instruction(
    answer: LlmInstruction, *, message: str, coins: frozenset[str]
) -> TradeInstruction | NeedsInput:
    """The structured instruction, with every field checked against the message."""

    if answer.kind == "missing":
        missing = (answer.missing or "unreadable").strip().lower()
        if missing == "stop":
            return NeedsInput("stop", "A stop is required. Add 'sl <price>'.")
        return NeedsInput("unreadable", _UNREADABLE)
    if answer.side is None or answer.coin is None or answer.entry is None:
        return NeedsInput("unreadable", _UNREADABLE)
    sides = message_sides(message)
    side = Side(answer.side)
    if sides != {side}:
        return NeedsInput("side", "I couldn't tell long from short in that message.")
    coin = answer.coin.strip().upper()
    if coin not in coins or coin not in message_coins(message, coins):
        return NeedsInput("coin", "That coin is not in the message or not on the list.")
    numbers = message_numbers(message)
    stop = _decimal(answer.stop, numbers)
    if stop is None:
        return NeedsInput("stop", "A stop is required. Add 'sl <price>'.")
    if answer.entry == "level":
        level = _decimal(answer.level, numbers)
        if level is None:
            return NeedsInput("unreadable", "I couldn't match the prices to your message.")
        kind = EntryKind.LEVEL
    else:
        if answer.level is not None or _NOW_WORDS.search(message) is None:
            return NeedsInput("entry", "Say 'now' for a market entry, or give a level.")
        level, kind = None, EntryKind.NOW
    targets: list[Decimal] = []
    for raw in answer.targets:
        target = _decimal(raw, numbers)
        if target is None:
            return NeedsInput("unreadable", "I couldn't match the prices to your message.")
        targets.append(target)
    risk = _risk(answer, numbers)
    if risk is None:
        return NeedsInput("risk", "I couldn't read the risk. Use 'risk 0.5R' or 'risk $50'.")
    if (answer.close_timeframe is None) != (answer.close_direction is None):
        return NeedsInput("unreadable", _UNREADABLE)
    data: list[MarketCondition] = []
    text = normalized(message)
    for item in answer.data_conditions:
        built = condition_from_llm(item, message=text, numbers=numbers)
        if isinstance(built, str):
            return NeedsInput("conditions", built)
        data.append(built)
    if len({c.kind for c in data}) != len(data):
        return NeedsInput("conditions", "Give each exchange-data condition once.")
    candles = answer.volume_slows or answer.no_spike or answer.close_timeframe is not None
    if kind is EntryKind.NOW and candles:
        return NeedsInput("entry", "Candle conditions need an entry price, not 'now'.")
    minutes = answer.expiry_minutes
    return TradeInstruction(
        side=side,
        coin=coin,
        kind=kind,
        stop=stop,
        level=level,
        targets=tuple(targets),
        risk=risk,
        expiry=(
            ExpirySpec()
            if minutes is None
            else ExpirySpec(end_of_day=False, duration=timedelta(minutes=minutes))
        ),
        conditions=Conditions(
            volume_slows=answer.volume_slows,
            no_spike=answer.no_spike,
            close_timeframe=answer.close_timeframe,
            close_direction=answer.close_direction,
            raw=answer.instant,
            data=tuple(data),
        ),
    )


def _risk(answer: LlmInstruction, numbers: set[Decimal]) -> RiskSpec | None:
    if answer.risk_r is not None and answer.risk_usd is not None:
        return None
    if answer.risk_r is not None:
        fraction = _decimal(answer.risk_r, numbers)
        if fraction is None or fraction > 1:
            return None
        return RiskSpec() if fraction == 1 else RiskSpec(RiskKind.R_FRACTION, fraction)
    if answer.risk_usd is not None:
        dollars = _decimal(answer.risk_usd, numbers)
        return None if dollars is None else RiskSpec(RiskKind.USD, dollars)
    return RiskSpec()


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
            return LlmRead(NeedsInput("unreadable", "I couldn't read that instruction."), prompt)
        try:
            answer = LlmInstruction.model_validate_json(raw)
        except ValidationError:
            return LlmRead(NeedsInput("unreadable", "I couldn't read that instruction."), prompt)
        return LlmRead(to_instruction(answer, message=text, coins=coins), prompt)


def router_completer(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    response_name: str = "telegram_trade_instruction",
    response_model: type[BaseModel] = LlmInstruction,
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
                    response_format=strict_response_format(response_name, response_model),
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
