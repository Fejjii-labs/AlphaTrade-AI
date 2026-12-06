"""Turn a parsed instruction into an exact armed plan, or refuse it. Pure; no IO.

Every check here is in memory. The execution claim (kill switch, safety epoch,
demo risk caps, daily loss, one entry per coin) runs later on the existing
canonical path and its BLOCK is final; this module never relaxes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal

from app.telegram_trade_instructions.contracts import (
    EntryKind,
    RiskKind,
    RiskSpec,
    Side,
    TradeInstruction,
)

# Default ladder when the message gives no take-profit: the bot's demo ladder
# shape (TP1 15%, TP2 50%, TP3 20%, runner 15%) at 1R / 2R / 3R.
DEFAULT_TARGET_R: tuple[Decimal, ...] = (Decimal("1"), Decimal("2"), Decimal("3"))
DEFAULT_TARGET_FRACTIONS: tuple[Decimal, ...] = (Decimal("0.15"), Decimal("0.5"), Decimal("0.2"))
DEFAULT_RUNNER_FRACTION = Decimal("0.15")


@dataclass(frozen=True, slots=True)
class MarketReference:
    """Current price with its source and freshness (AT market-data rules)."""

    price: Decimal
    observed_at: datetime
    source: str
    is_live: bool


@dataclass(frozen=True, slots=True)
class InstructionLimits:
    max_distance_percent: Decimal
    max_stop_percent: Decimal
    max_expiry: timedelta
    max_quote_age_seconds: int = 10


@dataclass(frozen=True, slots=True)
class PlannedTarget:
    price: Decimal
    fraction: Decimal
    r_multiple: Decimal


@dataclass(frozen=True, slots=True)
class ArmedPlan:
    instruction: TradeInstruction
    entry_reference: Decimal  # the market price ("now") or the level
    trigger_direction: str | None  # "rises_to" | "falls_to"; None for "now"
    stop: Decimal
    targets: tuple[PlannedTarget, ...]
    runner_fraction: Decimal
    risk: RiskSpec
    expires_at: datetime
    reference: MarketReference

    @property
    def risk_per_unit(self) -> Decimal:
        return abs(self.entry_reference - self.stop)


@dataclass(frozen=True, slots=True)
class Refusal:
    reason: str
    message: str


def validate(
    instruction: TradeInstruction,
    *,
    reference: MarketReference,
    now: datetime,
    limits: InstructionLimits,
) -> ArmedPlan | Refusal:
    stale = _reference_refusal(reference, now=now, limits=limits)
    if stale is not None:
        return stale
    price = reference.price
    if instruction.kind is EntryKind.NOW:
        entry = price
        direction = None
    else:
        assert instruction.level is not None
        entry = instruction.level
        if entry == price:
            return Refusal("level_at_price", "The price is already at your level. Use 'now'.")
        if _percent(abs(entry - price), price) > limits.max_distance_percent:
            return Refusal(
                "level_too_far",
                f"Your level is more than {_text(limits.max_distance_percent)}% from the "
                f"current price ({_text(price)}).",
            )
        direction = "rises_to" if entry > price else "falls_to"
    geometry = _geometry_refusal(instruction, entry=entry)
    if geometry is not None:
        return geometry
    if _percent(abs(entry - instruction.stop), entry) > limits.max_stop_percent:
        return Refusal(
            "stop_too_far",
            f"The stop is more than {_text(limits.max_stop_percent)}% from the entry.",
        )
    expires_at = _expiry(instruction, now=now, limits=limits)
    if isinstance(expires_at, Refusal):
        return expires_at
    targets, runner = _targets(instruction, entry=entry)
    return ArmedPlan(
        instruction=instruction,
        entry_reference=entry,
        trigger_direction=direction,
        stop=instruction.stop,
        targets=targets,
        runner_fraction=runner,
        risk=instruction.risk,
        expires_at=expires_at,
        reference=reference,
    )


def risk_budget_usd(
    risk: RiskSpec, *, equity: Decimal, risk_per_trade_percent: Decimal
) -> Decimal | Refusal:
    """Dollar risk for one instruction: the configured risk, or less. Never more."""

    if not equity.is_finite() or equity <= 0:
        return Refusal("equity_unverified", "Demo balance could not be read.")
    if not risk_per_trade_percent.is_finite() or risk_per_trade_percent <= 0:
        return Refusal("risk_settings_missing", "Risk per trade is not set.")
    configured = equity * risk_per_trade_percent / Decimal("100")
    if risk.kind is RiskKind.DEFAULT:
        return configured
    assert risk.value is not None
    if risk.kind is RiskKind.R_FRACTION:
        return configured * risk.value
    if risk.value > configured:
        return Refusal(
            "risk_above_configured",
            f"${_text(risk.value)} is above your normal risk per trade "
            f"(${_text(configured.quantize(Decimal('0.01')))}).",
        )
    return risk.value


def end_of_utc_day(now: datetime) -> datetime:
    day = now.astimezone(UTC).date()
    return datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)


def _reference_refusal(
    reference: MarketReference, *, now: datetime, limits: InstructionLimits
) -> Refusal | None:
    age = (now - reference.observed_at).total_seconds()
    if (
        not reference.is_live
        or not reference.price.is_finite()
        or reference.price <= 0
        or not 0 <= age <= limits.max_quote_age_seconds
    ):
        return Refusal("price_stale", "The current price could not be read fresh. Try again.")
    return None


def _geometry_refusal(instruction: TradeInstruction, *, entry: Decimal) -> Refusal | None:
    long = instruction.side is Side.LONG
    stop = instruction.stop
    if (long and not stop < entry) or (not long and not stop > entry):
        where = "below" if long else "above"
        return Refusal(
            "stop_wrong_side", f"For a {instruction.side.value} the stop must be {where} the entry."
        )
    previous = entry
    for target in instruction.targets:
        if (long and not target > previous) or (not long and not target < previous):
            where = "above" if long else "below"
            return Refusal(
                "target_wrong_side",
                f"Take-profits must be {where} the entry, each further than the last.",
            )
        previous = target
    return None


def _expiry(
    instruction: TradeInstruction, *, now: datetime, limits: InstructionLimits
) -> datetime | Refusal:
    duration = instruction.expiry.duration
    if instruction.expiry.end_of_day or duration is None:
        return end_of_utc_day(now)
    if duration > limits.max_expiry:
        hours = int(limits.max_expiry.total_seconds() // 3600)
        return Refusal("expiry_too_long", f"Expiry can be at most {hours} hours.")
    return now + duration


def _targets(
    instruction: TradeInstruction, *, entry: Decimal
) -> tuple[tuple[PlannedTarget, ...], Decimal]:
    risk = abs(entry - instruction.stop)
    sign = Decimal(1) if instruction.side is Side.LONG else Decimal(-1)
    if not instruction.targets:
        planned = tuple(
            PlannedTarget(price=entry + sign * r * risk, fraction=fraction, r_multiple=r)
            for r, fraction in zip(DEFAULT_TARGET_R, DEFAULT_TARGET_FRACTIONS, strict=True)
        )
        return planned, DEFAULT_RUNNER_FRACTION
    count = len(instruction.targets)
    share = (Decimal(1) / count).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    fractions = [share] * (count - 1) + [Decimal(1) - share * (count - 1)]
    planned = tuple(
        PlannedTarget(price=price, fraction=fraction, r_multiple=abs(price - entry) / risk)
        for price, fraction in zip(instruction.targets, fractions, strict=True)
    )
    return planned, Decimal("0")


def _percent(part: Decimal, whole: Decimal) -> Decimal:
    return part / whole * Decimal("100")


def _text(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text
