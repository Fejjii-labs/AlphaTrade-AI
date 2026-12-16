"""The sample week a guest demo sandbox sees on Research -> Week review (no real data).

The trades are fixed, made-up plans replayed on the synthetic candles of the Day review sample
with the same simulator and ladder; the "what if" numbers are computed with the page's own code.
Nothing is read from the database or an exchange. The output is identical on every call.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any
from uuid import UUID

from app.schemas.common import TradeDirection
from app.services.day_review import PATH_INTERVAL
from app.services.day_review_sample import SAMPLE_LADDER, _q, sample_candles
from app.services.day_review_sim import Family, PlanInput, SimResult, simulate
from app.services.week_review import HAND_STRATEGY, analyse_all
from app.services.week_review_math import (
    AFTER_EXIT_CANDLES,
    SIM_VERSION,
    TradeInput,
    summarize_week,
)

SAMPLE_WEEK = date(2026, 11, 16)  # a Monday inside the synthetic candle range
SAMPLE_NOW = datetime(2026, 12, 4, tzinfo=UTC)
SAMPLE_NOTE = (
    "Sample conclusion: two of the stops were hit and price then reached the first target. "
    "Worth testing a stop that sits a little beyond the last swing."
)
_FAMILY_LABEL = {"nested": "Nested", "sfp": "SFP", "d_line": "D-line"}
_MINUTES = {"15m": 15, "30m": 30, "1h": 60, "4h": 240}
_RISK_USD = Decimal("25")


@dataclass(frozen=True)
class _Spec:
    symbol: str
    family: Family
    timeframe: str
    direction: TradeDirection
    day: int  # 0 = Monday
    hour: int
    minute: int
    stop_pct: Decimal
    target_r: Decimal
    kind: str = "bot"


_TRADES: tuple[_Spec, ...] = (
    _Spec(
        "BTCUSDT", "nested", "30m", TradeDirection.LONG, 0, 2, 30, Decimal("0.6"), Decimal("2.4")
    ),
    _Spec("BTCUSDT", "nested", "30m", TradeDirection.SHORT, 1, 7, 0, Decimal("0.7"), Decimal("2")),
    _Spec("ETHUSDT", "sfp", "15m", TradeDirection.LONG, 2, 11, 15, Decimal("0.4"), Decimal("2.2")),
    _Spec("SOLUSDT", "nested", "30m", TradeDirection.SHORT, 3, 15, 0, Decimal("0.5"), Decimal("2")),
    _Spec("XRPUSDT", "d_line", "1h", TradeDirection.LONG, 4, 19, 0, Decimal("0.8"), Decimal("1.6")),
    _Spec("ETHUSDT", "nested", "1h", TradeDirection.SHORT, 5, 4, 0, Decimal("0.6"), Decimal("2.2")),
    _Spec(
        "BTCUSDT",
        "nested",
        "30m",
        TradeDirection.LONG,
        3,
        9,
        0,
        Decimal("0.5"),
        Decimal("2"),
        "hand",
    ),
)


def _plan(spec: _Spec) -> tuple[PlanInput, list[Any], list[Any]]:
    minutes = _MINUTES[spec.timeframe]
    confirmed_at = datetime.combine(SAMPLE_WEEK, datetime.min.time(), tzinfo=UTC) + timedelta(
        days=spec.day, hours=spec.hour, minutes=spec.minute
    )
    start = SAMPLE_WEEK - timedelta(days=6)
    begin = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
    end = SAMPLE_NOW
    path = sample_candles(spec.symbol, PATH_INTERVAL, begin, end)
    trigger = sample_candles(spec.symbol, spec.timeframe, begin, end)
    last = next(b for b in reversed(trigger) if b.interval_end <= confirmed_at)
    sign = Decimal(1) if spec.direction is TradeDirection.LONG else Decimal(-1)
    risk = last.close * spec.stop_pct / 100
    plan = PlanInput(
        family=spec.family,
        direction=spec.direction,
        confirmed_at=confirmed_at,
        stop=_q(float(last.close - sign * risk)),
        targets=(_q(float(last.close + sign * risk * spec.target_r)),),
        timeframe_minutes=minutes,
        target_fractions=(),
    )
    return plan, path, trigger


def _view(spec: _Spec, index: int, sim: SimResult) -> tuple[dict[str, Any], TradeInput]:
    assert sim.entry is not None and sim.entry_time is not None and sim.stop is not None
    assert sim.ladder is not None and sim.r is not None
    last_event = sim.events[-1]
    closed = sim.status == "closed"
    targets = [(leg.label, leg.price) for leg in sim.ladder.legs][:3]
    fills = [
        {"kind": e.kind, "time": e.time, "price": str(e.price)}
        for e in sim.events
        if e.kind in {"tp1", "tp2", "tp3", "stop"}
    ]
    # The simulator stamps an exit with its candle's start; a real fill lands inside the candle.
    exit_time = last_event.time + timedelta(minutes=1) if closed else None
    trade_input = TradeInput(
        direction=spec.direction,
        entry_time=sim.entry_time,
        entry_price=sim.entry,
        stop=sim.stop,
        targets=tuple(targets),
        exit_time=exit_time,
        exit_price=last_event.price if closed else None,
        timeframe_minutes=_MINUTES[spec.timeframe],
    )
    view = {
        "key": f"sample-{index:02d}",
        "kind": spec.kind,
        "symbol": spec.symbol,
        "direction": "long" if spec.direction is TradeDirection.LONG else "short",
        "strategy": HAND_STRATEGY if spec.kind == "hand" else _FAMILY_LABEL[spec.family],
        "timeframe": spec.timeframe,
        "status": "closed" if closed else "open",
        "entry_time": sim.entry_time,
        "entry_price": str(sim.entry),
        "stop": str(sim.stop),
        "targets": [{"label": label, "price": str(price)} for label, price in targets],
        "exit_time": exit_time,
        "exit_price": str(last_event.price) if closed else None,
        "exit_reason": ("stop_loss" if last_event.kind == "stop" else "take_profit")
        if closed
        else None,
        "r": float(sim.r) if closed else None,
        "net_pnl": str((sim.r * _RISK_USD).quantize(Decimal("0.01"))) if closed else None,
        "fills": fills,
        "what_if": None,
    }
    return view, trade_input


@lru_cache(maxsize=1)
def _sample_trades() -> tuple[dict[str, Any], ...]:
    views: list[dict[str, Any]] = []
    inputs: dict[UUID, TradeInput] = {}
    symbols: dict[UUID, str] = {}
    ids: dict[UUID, int] = {}
    from uuid import NAMESPACE_OID, uuid5

    for index, spec in enumerate(_TRADES):
        plan, path, trigger = _plan(spec)
        sim = simulate(plan, settings=SAMPLE_LADDER, path=path, trigger_bars=trigger)
        view, trade_input = _view(spec, index, sim)
        trade_id = uuid5(NAMESPACE_OID, view["key"])
        views.append(view)
        inputs[trade_id] = trade_input
        symbols[trade_id] = spec.symbol
        ids[trade_id] = index
    results, _skipped = analyse_all(inputs, symbols, now=SAMPLE_NOW, read_candles=sample_candles)
    for trade_id, result in results.items():
        views[ids[trade_id]]["what_if"] = result
    return tuple(views)


def sample_week(include_hand: bool) -> dict[str, Any]:
    """The review payload of ``SAMPLE_WEEK`` (same shape as a computed week)."""

    views = [dict(v) for v in _sample_trades() if include_hand or v["kind"] == "bot"]
    views.sort(key=lambda v: v["entry_time"])
    return {
        "computed_at": SAMPLE_NOW,
        "candle_source": "synthetic_sample",
        "after_exit_candles": AFTER_EXIT_CANDLES,
        "sim_version": SIM_VERSION,
        "trades": views,
        "summary": summarize_week(views),
        "candle_limit_skipped": 0,
        "truncated": False,
    }
