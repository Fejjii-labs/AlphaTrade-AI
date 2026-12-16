"""Rebuild an armed level instruction from its row, to resume watching after a restart.

Watches live in the process that armed them. When that process restarts, or the
Telegram lease moves to another replica, the row is all that is left: its parsed
instruction, the plan it was armed with (targets, guards, reference price),
trigger direction, expiry, arming time and dollar risk. Nothing is re-validated
against today's price: the instruction resumes exactly as the owner saw it armed,
and the entry still goes through the full governed claim (whose BLOCK is final).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.telegram_trade_instructions.contracts import (
    Conditions,
    EntryKind,
    ExpirySpec,
    RiskKind,
    RiskSpec,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.market_conditions import conditions_from_payload
from app.telegram_trade_instructions.validation import ArmedPlan, MarketReference, PlannedTarget


class NotResumableError(ValueError):
    """The row lacks what is needed to watch it again."""


def instruction_from_payload(
    parsed: dict[str, Any], *, conditions: dict[str, Any] | None = None
) -> TradeInstruction:
    """The inverse of ``TradeInstruction.to_payload`` (``conditions`` overrides the parsed
    ones, e.g. with the guards added at arming)."""

    risk = parsed.get("risk") or {}
    expiry = parsed.get("expiry") or {}
    seconds = expiry.get("seconds")
    flags = conditions if conditions is not None else (parsed.get("conditions") or {})
    level = parsed.get("level")
    return TradeInstruction(
        side=Side(parsed["side"]),
        coin=str(parsed["coin"]),
        kind=EntryKind(parsed["kind"]),
        stop=Decimal(str(parsed["stop"])),
        level=None if level is None else Decimal(str(level)),
        targets=tuple(Decimal(str(t)) for t in parsed.get("targets") or ()),
        risk=RiskSpec(
            kind=RiskKind(risk.get("kind", RiskKind.DEFAULT.value)),
            value=None if risk.get("value") is None else Decimal(str(risk["value"])),
        ),
        expiry=ExpirySpec(
            end_of_day=bool(expiry.get("end_of_day", True)),
            duration=None if seconds is None else timedelta(seconds=int(seconds)),
        ),
        conditions=Conditions(
            volume_slows=bool(flags.get("volume_slows", False)),
            no_spike=bool(flags.get("no_spike", False)),
            close_timeframe=flags.get("close_timeframe"),
            close_direction=flags.get("close_direction"),
            raw=bool(flags.get("raw", False)),
            data=conditions_from_payload(flags.get("data")),
        ),
    )


def armed_plan_from_row(
    *,
    parsed: dict[str, Any] | None,
    plan: dict[str, Any] | None,
    trigger_direction: str | None,
    expires_at: datetime,
) -> ArmedPlan:
    if not parsed or not plan or trigger_direction is None:
        raise NotResumableError("missing parsed instruction, plan or trigger direction")
    try:
        instruction = instruction_from_payload(parsed, conditions=plan.get("conditions"))
        if instruction.kind is not EntryKind.LEVEL or instruction.level is None:
            raise NotResumableError("only level instructions are watched")
        reference = MarketReference(
            price=Decimal(str(plan["reference_price"])),
            observed_at=datetime.fromisoformat(str(plan["reference_observed_at"])),
            source=str(plan.get("reference_source", "row")),
            is_live=True,
        )
        targets = tuple(
            PlannedTarget(
                price=Decimal(str(t["price"])),
                fraction=Decimal(str(t["fraction"])),
                r_multiple=Decimal(str(t["r"])),
            )
            for t in plan.get("targets") or ()
        )
        return ArmedPlan(
            instruction=instruction,
            entry_reference=Decimal(str(plan["entry_reference"])),
            trigger_direction=trigger_direction,
            stop=instruction.stop,
            targets=targets,
            runner_fraction=Decimal(str(plan.get("runner_fraction", "0"))),
            risk=instruction.risk,
            expires_at=expires_at,
            reference=reference,
            targets_source=str(plan.get("targets_source", "explicit")),
        )
    except NotResumableError:
        raise
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise NotResumableError(type(exc).__name__) from exc
