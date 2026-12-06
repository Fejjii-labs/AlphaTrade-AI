"""The sample run a guest demo sandbox sees on Research -> Results (no real data).

Made-up Nested trades on the same seeded random-walk candles as the sample Day review
(``day_review_sample``), each replayed twice with the Day review simulator: once with the
current ladder and once with a sample idea ("Stop to break-even after TP1"). The output has the
shape of a lab per-run file (``research/lab/export_web.py``), so the Results page draws its
side-by-side charts for a guest on candles the guest route serves for the same coins.

Nothing here reads the database, an exchange, the lab data or a model, and nothing is scored
or logged on the leaderboard. Display only. The output is identical on every call.

Write the committed copy with ``python -m app.services.research_results_sample --write``;
``tests/test_research_results_sample.py`` fails when it is stale.
"""

from __future__ import annotations

import json
import random
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.schemas.common import TradeDirection
from app.services.day_review import PATH_INTERVAL
from app.services.day_review_sample import SAMPLE_LADDER, sample_candles
from app.services.day_review_sim import PlanInput, SimResult, simulate

SAMPLE_RUN_TITLE = "Stop to break-even after TP1 (sample)"
SAMPLE_RUN_FILE = "frontend/public/research-lab/sample/sample-run.json"
SAMPLE_COINS = ("BTCUSDT", "ETHUSDT", "ZECUSDT", "TAOUSDT", "HYPEUSDT")
_TIMEFRAMES = {"15m": 15, "30m": 30, "1h": 60}
_SEED = 20261206
_FIRST = datetime(2026, 11, 13, tzinfo=UTC)
_LAST = datetime(2026, 12, 1, tzinfo=UTC)
_RANGE_START = datetime(2026, 11, 10, tzinfo=UTC)
_RANGE_END = datetime(2026, 12, 4, tzinfo=UTC)
_PERIODS = (
    ("Week 1", datetime(2026, 11, 13, tzinfo=UTC)),
    ("Week 2", datetime(2026, 11, 20, tzinfo=UTC)),
    ("Week 3", datetime(2026, 11, 27, tzinfo=UTC)),
)
_TOP = 12
_CANDIDATE_LADDER = replace(SAMPLE_LADDER, breakeven=True)
_FILL_KIND = {"tp1": "target", "tp2": "target", "tp3": "target", "stop": "stop"}


def _seconds(value: datetime) -> int:
    return int(value.timestamp())


def _price(value: Decimal | float) -> float:
    """Display rounding of made-up prices (the ladder maths keeps full precision)."""

    number = float(value)
    return float(f"{number:.6g}") if number < 100 else round(number, 2)


def _period(at: datetime) -> str:
    label = _PERIODS[0][0]
    for name, start in _PERIODS:
        if at >= start:
            label = name
    return label


def _side(result: SimResult) -> dict[str, Any]:
    assert result.ladder is not None and result.r is not None and result.exit_time is not None
    fills = [
        [_seconds(e.time), float(e.fraction), _price(e.price), _FILL_KIND.get(e.kind, "other")]
        for e in result.events
        if e.kind in _FILL_KIND or e.kind == "exit"
    ]
    return {
        "taken": True,
        "r": float(result.r),
        "targets": [[_price(leg.price), float(leg.fraction)] for leg in result.ladder.legs],
        "fills": fills,
        "exitTime": _seconds(result.exit_time),
    }


def _plans() -> list[tuple[str, str, PlanInput]]:
    """Fixed, made-up continuation plans: direction follows the recent drift of the walk."""

    rng = random.Random(_SEED)
    out: list[tuple[str, str, PlanInput]] = []
    for symbol in SAMPLE_COINS:
        at = _FIRST + timedelta(hours=rng.randint(0, 6))
        while at < _LAST:
            tf = rng.choice(tuple(_TIMEFRAMES))
            minutes = _TIMEFRAMES[tf]
            confirmed = at - timedelta(minutes=at.minute % minutes)
            bars = sample_candles(
                symbol, tf, confirmed - timedelta(minutes=minutes * 12), confirmed
            )
            if len(bars) >= 12:
                last, first = bars[-1].close, bars[0].close
                long = last >= first
                sign = Decimal(1) if long else Decimal(-1)
                risk = last * Decimal(str(round(rng.uniform(0.6, 1.2), 2))) / 100
                plan = PlanInput(
                    family="nested",
                    direction=TradeDirection.LONG if long else TradeDirection.SHORT,
                    confirmed_at=confirmed,
                    stop=last - sign * risk,
                    targets=(last + sign * risk * Decimal(str(round(rng.uniform(1.8, 2.6), 2))),),
                    timeframe_minutes=minutes,
                )
                out.append((symbol, tf, plan))
            at += timedelta(hours=rng.randint(9, 20))
    return out


def _rows(trades: list[dict[str, Any]], key: str, order: tuple[str, ...]) -> list[dict[str, Any]]:
    groups: dict[str, list[float]] = {label: [] for label in order}
    for trade in trades:
        groups.setdefault(trade[key], []).append(trade["delta"])
    return [
        {
            "label": label,
            "trades": len(deltas),
            "diff": round(sum(deltas) / len(deltas), 4),
            "diffNetR": round(sum(deltas), 2),
            "countChange": 0,
        }
        for label, deltas in groups.items()
        if deltas
    ]


def sample_run() -> dict[str, Any]:
    """The sample per-run file (same shape as a lab ``runs/<key12>_<set>.json``)."""

    trades: list[dict[str, Any]] = []
    for symbol, tf, plan in _plans():
        path = sample_candles(symbol, PATH_INTERVAL, _RANGE_START, _RANGE_END)
        trigger = sample_candles(symbol, tf, _RANGE_START, _RANGE_END)
        base = simulate(plan, settings=SAMPLE_LADDER, path=path, trigger_bars=trigger)
        cand = simulate(plan, settings=_CANDIDATE_LADDER, path=path, trigger_bars=trigger)
        if base.status != "closed" or cand.status != "closed":
            continue
        assert base.entry is not None and base.entry_time is not None
        direction = plan.direction.value
        trades.append(
            {
                "id": f"nested-{symbol}-{tf}-{_seconds(base.entry_time) * 1000}-{direction}",
                "symbol": symbol,
                "tf": tf,
                "family": "nested",
                "direction": direction,
                "period": _period(base.entry_time),
                "entryTime": _seconds(base.entry_time),
                "entry": _price(base.entry),
                "stop": _price(plan.stop),
                "delta": round(float(cand.r - base.r), 3),  # type: ignore[operator]
                "base": _side(base),
                "cand": _side(cand),
            }
        )
    improved = sorted(
        (t for t in trades if t["base"]["r"] < 0 and t["delta"] > 0), key=lambda t: -t["delta"]
    )
    worsened = sorted(
        (t for t in trades if t["base"]["r"] > 0 and t["delta"] < 0), key=lambda t: t["delta"]
    )
    return {
        "version": 1,
        "fingerprint": "sample",
        "set": "sample",
        "slippageBps": 0,
        "trades": len(trades),
        "breakdowns": {
            "coin": _rows(trades, "symbol", SAMPLE_COINS),
            "period": _rows(trades, "period", tuple(name for name, _ in _PERIODS)),
            "timeframe": _rows(trades, "tf", tuple(_TIMEFRAMES)),
        },
        "lists": {
            "improvedTotal": len(improved),
            "worsenedTotal": len(worsened),
            "improved": improved[:_TOP],
            "worsened": worsened[:_TOP],
        },
    }


def render() -> str:
    return json.dumps(sample_run(), indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":  # pragma: no cover - maintainer command
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: python -m app.services.research_results_sample --write")
    target = Path(__file__).resolve().parents[4] / SAMPLE_RUN_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(), encoding="utf-8")
    print(f"wrote {target}")
