"""The sample day a guest demo sandbox sees on Research -> Day review (no real data).

Candles are a seeded random walk and the setups are fixed, synthetic plans; both are built in
code, never read from the database or an exchange. The setups are simulated with the same
code as the bot's own review, using the ladder the bot runs on staging, so a guest sees the
real page with made-up numbers. The output is identical on every call.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any

from app.schemas.common import TradeDirection
from app.services.day_review import PATH_INTERVAL, setup_view, summarize, what_if
from app.services.day_review_setups import (
    DaySetup,
    Marker,
    Outcome,
    day_bounds,
    gate_for,
    setup_key,
)
from app.services.day_review_sim import (
    SIM_VERSION,
    Candle,
    Family,
    LadderSettings,
    PlanInput,
    aggregate,
    simulate,
)

SAMPLE_DAY = date(2026, 11, 30)
SAMPLE_LADDER = LadderSettings(
    ladder_families=frozenset({"nested"}),
    tp1_r=Decimal("0.75"),
    nested_targets="first_level",
    breakeven=False,
)
# Made-up starting prices. Each coin has its own seeded walk, so adding one changes no other.
_COINS = {
    "BTCUSDT": Decimal("91000"),
    "ETHUSDT": Decimal("3050"),
    "SOLUSDT": Decimal("142"),
    "ZECUSDT": Decimal("385"),
    "TAOUSDT": Decimal("412"),
    "HYPEUSDT": Decimal("31.5"),
}
_SEED = 20261130
_RANGE_START = datetime(2026, 11, 10, tzinfo=UTC)
_RANGE_END = datetime(2026, 12, 4, tzinfo=UTC)
_MINUTES = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240}


@dataclass(frozen=True)
class _Spec:
    symbol: str
    family: Family
    timeframe: str
    direction: TradeDirection
    hour: int
    minute: int
    outcome: Outcome
    reason: str | None
    stage: str
    stop_pct: Decimal
    target_r: Decimal


_SETUPS: tuple[_Spec, ...] = (
    _Spec(
        "BTCUSDT",
        "nested",
        "30m",
        TradeDirection.LONG,
        2,
        30,
        "traded",
        None,
        "N2",
        Decimal("0.6"),
        Decimal("2.4"),
    ),
    _Spec(
        "BTCUSDT",
        "nested",
        "1h",
        TradeDirection.SHORT,
        7,
        0,
        "turned_down",
        "nested_against_4h_trend",
        "N2",
        Decimal("0.7"),
        Decimal("2"),
    ),
    _Spec(
        "BTCUSDT",
        "sfp",
        "15m",
        TradeDirection.SHORT,
        11,
        15,
        "turned_down",
        "sfp_execution_plan_not_authorized",
        "",
        Decimal("0.4"),
        Decimal("2.2"),
    ),
    _Spec(
        "BTCUSDT",
        "nested",
        "30m",
        TradeDirection.LONG,
        15,
        0,
        "never_confirmed",
        None,
        "N1",
        Decimal("0.5"),
        Decimal("2"),
    ),
    _Spec(
        "BTCUSDT",
        "d_line",
        "1h",
        TradeDirection.LONG,
        19,
        0,
        "turned_down",
        "dline_quote_reward_risk_below_minimum",
        "dline_attempt_1",
        Decimal("0.8"),
        Decimal("1.6"),
    ),
    _Spec(
        "ETHUSDT",
        "nested",
        "30m",
        TradeDirection.LONG,
        3,
        0,
        "turned_down",
        "nested_stage_below_minimum_on_demo",
        "N1",
        Decimal("0.8"),
        Decimal("2.5"),
    ),
    _Spec(
        "ETHUSDT",
        "nested",
        "1h",
        TradeDirection.SHORT,
        9,
        0,
        "turned_down",
        "demo_liquidation_inside_stop_buffer",
        "N3",
        Decimal("0.9"),
        Decimal("2"),
    ),
    _Spec(
        "ETHUSDT",
        "nested",
        "30m",
        TradeDirection.LONG,
        13,
        30,
        "turned_down",
        "autonomous_symbol_position_open",
        "N2",
        Decimal("0.7"),
        Decimal("2.2"),
    ),
    _Spec(
        "ETHUSDT",
        "sfp",
        "15m",
        TradeDirection.LONG,
        17,
        45,
        "never_confirmed",
        None,
        "",
        Decimal("0.5"),
        Decimal("2"),
    ),
    _Spec(
        "SOLUSDT",
        "nested",
        "1h",
        TradeDirection.LONG,
        1,
        0,
        "turned_down",
        "nested_stage_below_minimum_on_demo",
        "N1",
        Decimal("1.1"),
        Decimal("2.4"),
    ),
    _Spec(
        "SOLUSDT",
        "nested",
        "30m",
        TradeDirection.SHORT,
        6,
        30,
        "never_confirmed",
        None,
        "N1",
        Decimal("1"),
        Decimal("2"),
    ),
    _Spec(
        "SOLUSDT",
        "nested",
        "30m",
        TradeDirection.SHORT,
        12,
        0,
        "turned_down",
        "nested_against_4h_trend",
        "N2",
        Decimal("1"),
        Decimal("2.6"),
    ),
    _Spec(
        "SOLUSDT",
        "d_line",
        "1h",
        TradeDirection.SHORT,
        16,
        0,
        "never_confirmed",
        None,
        "dline_attempt_1",
        Decimal("1.2"),
        Decimal("2"),
    ),
    _Spec(
        "SOLUSDT",
        "nested",
        "30m",
        TradeDirection.LONG,
        20,
        30,
        "turned_down",
        "demo_liquidation_inside_stop",
        "N2",
        Decimal("0.9"),
        Decimal("2.2"),
    ),
)


@lru_cache(maxsize=8)
def _path(symbol: str) -> tuple[Candle, ...]:
    """Seeded 5-minute random walk with slow trend swings (made-up prices)."""

    rng = random.Random(f"{_SEED}:{symbol}")
    price = float(_COINS[symbol])
    step = timedelta(minutes=5)
    out: list[Candle] = []
    t = _RANGE_START
    drift = 0.0
    i = 0
    while t < _RANGE_END:
        if i % 96 == 0:
            drift = rng.uniform(-0.00035, 0.00035)
        move = drift + rng.gauss(0, 0.0016)
        open_ = price
        close = price * (1 + move)
        high = max(open_, close) * (1 + abs(rng.gauss(0, 0.0007)))
        low = min(open_, close) * (1 - abs(rng.gauss(0, 0.0007)))
        out.append(Candle(t, t + step, _q(open_), _q(high), _q(low), _q(close)))
        price = close
        t += step
        i += 1
    return tuple(out)


def _q(value: float) -> Decimal:
    return Decimal(f"{value:.6g}") if value < 100 else Decimal(f"{value:.2f}")


def sample_candles(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
    """Synthetic candles of ``interval`` inside ``[start, end)``; empty for unknown coins."""

    if symbol not in _COINS or interval not in _MINUTES:
        return []
    bars = aggregate(_path(symbol), _MINUTES[interval])
    return [b for b in bars if b.interval_start >= start and b.interval_end <= end]


@lru_cache(maxsize=1)
def sample_review() -> dict[str, Any]:
    """The review payload for ``SAMPLE_DAY`` (same shape as a stored review)."""

    day_start, day_end = day_bounds(SAMPLE_DAY)
    views = []
    for spec in _SETUPS:
        setup, path, trigger = _build(spec, day_start)
        result = None
        if setup.plan is not None:
            result = simulate(setup.plan, settings=SAMPLE_LADDER, path=path, trigger_bars=trigger)
        if spec.outcome == "traded" and result is not None and result.r is not None:
            setup.real_status = result.status
            setup.real_r = float(result.r) if result.status == "closed" else None
        views.append(setup_view(setup, None, result))
    return {
        "day": SAMPLE_DAY,
        "computed_at": day_end + timedelta(days=3),
        "final": True,
        "sim_version": SIM_VERSION,
        "candle_source": "synthetic_sample",
        "ladder": SAMPLE_LADDER.as_dict(),
        "summary": summarize(views),
        "setups": views,
        "what_if": what_if(views),
    }


def _build(spec: _Spec, day_start: datetime) -> tuple[DaySetup, list[Candle], list[Candle]]:
    minutes = _MINUTES[spec.timeframe]
    step = timedelta(minutes=minutes)
    confirmed_at = day_start + timedelta(hours=spec.hour, minutes=spec.minute)
    path = sample_candles(spec.symbol, PATH_INTERVAL, _RANGE_START, _RANGE_END)
    trigger = sample_candles(spec.symbol, spec.timeframe, _RANGE_START, _RANGE_END)
    last = next(b for b in reversed(trigger) if b.interval_end <= confirmed_at)
    sign = Decimal(1) if spec.direction is TradeDirection.LONG else Decimal(-1)
    risk = last.close * spec.stop_pct / 100
    stop = _q(float(last.close - sign * risk))
    target = _q(float(last.close + sign * risk * spec.target_r))
    confirmed = spec.outcome != "never_confirmed"
    plan = (
        PlanInput(
            family=spec.family,
            direction=spec.direction,
            confirmed_at=confirmed_at,
            stop=stop,
            targets=(target,)
            if spec.family != "d_line"
            else (_q(float(last.close + sign * risk)), target),
            timeframe_minutes=minutes,
            target_fractions=(Decimal("0.15"), Decimal("0.7")) if spec.family == "d_line" else (),
            runner_fraction=Decimal("0.15") if spec.family == "d_line" else Decimal(0),
        )
        if confirmed
        else None
    )
    observed_at = confirmed_at if confirmed else confirmed_at + step * 2
    markers = [
        Marker("pattern_start", confirmed_at - step * 9),
        Marker("impulse", confirmed_at - step * 6),
        Marker("pullback", confirmed_at - step * 3),
    ]
    if confirmed:
        markers.append(Marker("confirmation", confirmed_at - step))
    skip = spec.reason if spec.outcome == "turned_down" else None
    key = setup_key(spec.symbol, spec.timeframe, spec.direction.value, observed_at, spec.stage)
    setup = DaySetup(
        key=key,
        setup_ids=[],
        symbol=spec.symbol,
        timeframe=spec.timeframe,
        direction=spec.direction,
        family=spec.family,
        stage=spec.stage,
        observed_at=observed_at,
        state="COMPLETED"
        if spec.outcome == "traded"
        else "BLOCKED_BY_RISK"
        if confirmed
        else "EXPIRED",
        outcome=spec.outcome,
        reached_final_check=confirmed,
        skip_reason=skip,
        gate=gate_for(skip, spec.family) if skip else None,
        plan=plan,
        plan_entry=last.close if confirmed else None,
        markers=markers,
    )
    return setup, path, trigger
