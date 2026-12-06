"""Turn a parsed instruction into an exact armed plan, or refuse it. Pure; no IO.

Every check here is in memory. The execution claim (kill switch, safety epoch,
demo risk caps, daily loss, one entry per coin) runs later on the existing
canonical path and its BLOCK is final; this module never relaxes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.telegram_trade_instructions.contracts import (
    EntryKind,
    RiskKind,
    RiskSpec,
    Side,
    TradeInstruction,
)

# The bot's ladder sizes (``first_level_ladder_legs``): TP1 15%, then 50% + 20%
# with a third level, or 70% with two; a 15% runner trails after the last target.
# With no take-profit in the message the executor places TP2/TP3 at the next
# support/resistance levels; this standard ladder (TP1 1R, TP2 = TP1 + 1R) is the
# fallback when no level is found, and the reply says so.
RUNNER_FRACTION = Decimal("0.15")
LADDER_FRACTIONS: dict[int, tuple[Decimal, ...]] = {
    1: (Decimal("1"),),
    2: (Decimal("0.15"), Decimal("0.7")),
    3: (Decimal("0.15"), Decimal("0.5"), Decimal("0.2")),
}
STANDARD_TARGET_R: tuple[Decimal, ...] = (Decimal("1"), Decimal("2"))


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
    # A take-profit at most this many R from the entry, and this percent of the entry.
    max_target_r: Decimal = Decimal("20")
    max_target_percent: Decimal = Decimal("30")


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
    # ``explicit`` (the message's TPs), ``standard`` (no level found) or ``structure``.
    targets_source: str = "explicit"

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
    risk = abs(entry - instruction.stop)
    for target in instruction.targets:
        distance = abs(target - entry)
        if (
            distance > limits.max_target_r * risk
            or _percent(distance, entry) > limits.max_target_percent
        ):
            return Refusal(
                "target_too_far",
                f"Take-profit {_text(target)} is too far from the entry (over "
                f"{_text(limits.max_target_r)}R or {_text(limits.max_target_percent)}%).",
            )
    expires_at = _expiry(instruction, now=now, limits=limits)
    if isinstance(expires_at, Refusal):
        return expires_at
    risk_refusal = _risk_refusal(instruction.risk)
    if risk_refusal is not None:
        return risk_refusal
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
        targets_source="explicit" if instruction.targets else "standard",
    )


def ladder_targets(
    prices: tuple[Decimal, ...], *, entry: Decimal, stop: Decimal
) -> tuple[tuple[PlannedTarget, ...], Decimal]:
    """Targets at ``prices`` with the bot's ladder sizes; one price closes in full."""

    risk = abs(entry - stop)
    fractions = LADDER_FRACTIONS[len(prices)]
    planned = tuple(
        PlannedTarget(price=price, fraction=fraction, r_multiple=abs(price - entry) / risk)
        for price, fraction in zip(prices, fractions, strict=True)
    )
    return planned, Decimal("0") if len(prices) == 1 else RUNNER_FRACTION


def _risk_refusal(risk: RiskSpec) -> Refusal | None:
    if risk.kind is RiskKind.DEFAULT:
        return None
    value = risk.value
    if value is None or not value.is_finite() or value <= 0:
        return Refusal("risk_invalid", "Risk must be above zero.")
    if risk.kind is RiskKind.R_FRACTION and value > 1:
        return Refusal("risk_above_configured", "Risk can be at most 1R (your normal risk).")
    return None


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
    refusal = _risk_refusal(risk)
    if refusal is not None:
        return refusal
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
    if instruction.targets:
        return ladder_targets(instruction.targets, entry=entry, stop=instruction.stop)
    risk = abs(entry - instruction.stop)
    sign = Decimal(1) if instruction.side is Side.LONG else Decimal(-1)
    prices = tuple(entry + sign * r * risk for r in STANDARD_TARGET_R)
    return ladder_targets(prices, entry=entry, stop=instruction.stop)


def _percent(part: Decimal, whole: Decimal) -> Decimal:
    return part / whole * Decimal("100")


def _text(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text
