"""Validation and messages for Telegram trade instructions (plan 2026-12-06)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.telegram_trade_instructions import messages
from app.telegram_trade_instructions.contracts import RiskKind, RiskSpec, TradeInstruction
from app.telegram_trade_instructions.parser import parse
from app.telegram_trade_instructions.validation import (
    ArmedPlan,
    InstructionLimits,
    MarketReference,
    Refusal,
    end_of_utc_day,
    risk_budget_usd,
    validate,
)

D = Decimal
NOW = datetime(2026, 12, 6, 14, 30, tzinfo=UTC)
LIMITS = InstructionLimits(
    max_distance_percent=D("8"), max_stop_percent=D("10"), max_expiry=timedelta(hours=72)
)


def _ref(price: str, *, age: float = 1.0, live: bool = True) -> MarketReference:
    return MarketReference(
        price=D(price),
        observed_at=NOW - timedelta(seconds=age),
        source="blofin_demo_ticker",
        is_live=live,
    )


def _instruction(text: str) -> TradeInstruction:
    parsed = parse(text)
    assert isinstance(parsed, TradeInstruction), parsed
    return parsed


def _plan(text: str, price: str = "3150") -> ArmedPlan:
    result = validate(_instruction(text), reference=_ref(price), now=NOW, limits=LIMITS)
    assert isinstance(result, ArmedPlan), result
    return result


def _refusal(text: str, price: str = "3150", **ref: object) -> Refusal:
    result = validate(_instruction(text), reference=_ref(price, **ref), now=NOW, limits=LIMITS)  # type: ignore[arg-type]
    assert isinstance(result, Refusal), result
    return result


def test_now_trade_uses_the_current_price_and_standard_ladder() -> None:
    plan = _plan("long ETH now sl 3120")
    assert plan.entry_reference == D("3150")
    assert plan.trigger_direction is None
    assert plan.targets_source == "standard"
    assert [t.price for t in plan.targets] == [D("3180"), D("3210")]
    assert [t.r_multiple for t in plan.targets] == [D("1"), D("2")]
    assert [t.fraction for t in plan.targets] == [D("0.15"), D("0.7")]
    assert sum(t.fraction for t in plan.targets) + plan.runner_fraction == 1
    assert plan.expires_at == datetime(2026, 12, 7, tzinfo=UTC)


def test_level_direction_and_explicit_targets() -> None:
    breakout = _plan("long ETH @3180 sl 3120 tp 3240 3300")
    assert breakout.trigger_direction == "rises_to"
    assert breakout.targets_source == "explicit"
    assert [t.fraction for t in breakout.targets] == [D("0.15"), D("0.7")]
    assert breakout.runner_fraction == D("0.15")
    assert breakout.targets[0].r_multiple == 1
    pullback = _plan("long ETH @3100 sl 3050")
    assert pullback.trigger_direction == "falls_to"
    three = _plan("short ETH 3200 sl 3260 tp 3140 3080 3020")
    assert [t.fraction for t in three.targets] == [D("0.15"), D("0.5"), D("0.2")]
    single = _plan("short ETH 3200 sl 3260 tp 3140")
    assert [t.fraction for t in single.targets] == [D("1")]
    assert single.runner_fraction == 0


def test_risk_fraction_is_bounded_in_validation_too() -> None:
    from dataclasses import replace

    from app.telegram_trade_instructions.contracts import RiskSpec

    instruction = _instruction("long ETH now sl 3120")
    for value in (D("1.5"), D("0"), D("-1")):
        bad = replace(instruction, risk=RiskSpec(kind=RiskKind.R_FRACTION, value=value))
        result = validate(bad, reference=_ref("3150"), now=NOW, limits=LIMITS)
        assert isinstance(result, Refusal)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("long ETH now sl 3160", "stop_wrong_side"),
        ("short ETH now sl 3100", "stop_wrong_side"),
        ("long ETH @3180 sl 3190", "stop_wrong_side"),
        ("long ETH @3180 sl 3120 tp 3170", "target_wrong_side"),
        ("long ETH @3180 sl 3120 tp 3300 3250", "target_wrong_side"),
        ("short ETH @3180 sl 3220 tp 3190", "target_wrong_side"),
        ("long ETH @3500 sl 3450", "level_too_far"),
        ("long ETH @2800 sl 2750", "level_too_far"),
        ("long ETH @3150 sl 3100", "level_at_price"),
        ("long ETH now sl 2800", "stop_too_far"),
        ("long ETH @3180 sl 3120 exp 4d", "expiry_too_long"),
        ("long ETH @3180 sl 3120 tp 4600", "target_too_far"),
        ("long ETH @3180 sl 3170 tp 3500", "target_too_far"),
    ],
)
def test_refusals(text: str, reason: str) -> None:
    assert _refusal(text).reason == reason


@pytest.mark.parametrize(("age", "live"), [(30.0, True), (1.0, False), (-5.0, True)])
def test_stale_or_degraded_price_refuses(age: float, live: bool) -> None:
    assert _refusal("long ETH now sl 3120", age=age, live=live).reason == "price_stale"


def test_duration_expiry() -> None:
    plan = _plan("long ETH @3180 sl 3120 exp 4h")
    assert plan.expires_at == NOW + timedelta(hours=4)


def test_end_of_day_is_next_midnight_utc() -> None:
    assert end_of_utc_day(datetime(2026, 12, 6, 23, 59, tzinfo=UTC)) == datetime(
        2026, 12, 7, tzinfo=UTC
    )


def test_risk_budget_never_above_configured() -> None:
    equity, percent = D("10000"), D("0.5")
    assert risk_budget_usd(RiskSpec(), equity=equity, risk_per_trade_percent=percent) == D("50")
    half = RiskSpec(kind=RiskKind.R_FRACTION, value=D("0.5"))
    assert risk_budget_usd(half, equity=equity, risk_per_trade_percent=percent) == D("25")
    smaller = RiskSpec(kind=RiskKind.USD, value=D("30"))
    assert risk_budget_usd(smaller, equity=equity, risk_per_trade_percent=percent) == D("30")
    larger = RiskSpec(kind=RiskKind.USD, value=D("80"))
    refused = risk_budget_usd(larger, equity=equity, risk_per_trade_percent=percent)
    assert isinstance(refused, Refusal) and refused.reason == "risk_above_configured"
    bad = risk_budget_usd(RiskSpec(), equity=D("0"), risk_per_trade_percent=percent)
    assert isinstance(bad, Refusal) and bad.reason == "equity_unverified"


def test_armed_message_has_dollars_next_to_r_and_no_ids() -> None:
    plan = _plan("long ETH @3180 sl 3120 tp 3240 3300 if vol slows")
    text = messages.format_armed(plan, risk_usd=D("50"))
    assert text.startswith("✅ Armed: ETH long")
    assert "when price rises to 3180" in text
    assert "Stop: 3120 (risk $50.00)" in text
    assert "TP1: 3240 · 1.00R = +$7.50 on 15%" in text
    assert "TP2: 3300 · 2.00R = +$70.00 on 70%" in text
    assert "Runner: 15% after the last target" in text
    assert "Only if: volume slows" in text
    assert "Tap Cancel to undo." in text
    assert "-" not in text.split("\n")[0]
    entered = messages.format_armed(plan, risk_usd=D("50"), entered=True)
    assert entered.startswith("✅ Entered") and "Cancel" not in entered


def test_cancel_callback_round_trip() -> None:
    identity = uuid4()
    data = messages.cancel_callback_data(identity)
    assert len(data) <= 64
    assert messages.parse_cancel_callback(data) == identity
    assert messages.parse_cancel_callback("sfp1:abc") is None
    assert messages.parse_cancel_callback("ti1:c:not-a-uuid") is None
    keyboard = messages.cancel_keyboard(identity)
    assert keyboard == {"inline_keyboard": [[{"text": "Cancel", "callback_data": data}]]}
