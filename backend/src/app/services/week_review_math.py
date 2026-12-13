"""Where a trade could have been better, from candles (Research "Week review"). Pure code.

No database, network or clock. The rules follow Day review's simulation (5-minute closed
candles, the stop checked before the targets inside a candle, no fees, no funding) and are
stated on the page. See ``docs/plans/research_week_review.md``.

All numbers are in R, where 1 R = |entry price - planned stop|:

- **MFE**: best move in the trade's favour up to the exit.
- **MAE**: worst move against it up to the candle that first reached TP1, or up to the exit
  when TP1 was not reached.
- **Targets**: reached during the trade, reached after the exit within the next
  ``AFTER_EXIT_CANDLES`` candles of the trade's own timeframe, or not reached.
- **Stopped trade** (closed at a loss that touched its stop): the smallest wider stop that
  would have survived until price reached TP1, if TP1 was reached after the exit.
- **Winner**: how far price ran past the final exit price, in R.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any

from app.schemas.common import TradeDirection
from app.services.day_review_sim import Candle

SIM_VERSION = "week-review/v1"
AFTER_EXIT_CANDLES = 48  # trigger candles read after the exit (stated on the page)
MAX_TIMEFRAME_MINUTES = 240  # longest trigger timeframe the after-exit window is built for
IN_PROFIT_R = Decimal("0.1")  # "was in profit" = at least this far in favour
_PATH_MINUTES = 5
_Q = Decimal("0.01")


def week_bounds(day: date) -> tuple[date, date]:
    """Monday and the following Monday (exclusive end) of the UTC week that holds ``day``."""

    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=7)


def week_range(week_start: date) -> tuple[datetime, datetime]:
    start = datetime.combine(week_start, time.min, tzinfo=UTC)
    return start, start + timedelta(days=7)


@dataclass(frozen=True, slots=True)
class TradeInput:
    direction: TradeDirection
    entry_time: datetime
    entry_price: Decimal
    stop: Decimal | None
    targets: tuple[tuple[str, Decimal], ...]  # (label, price), TP1 first
    exit_time: datetime | None
    exit_price: Decimal | None
    timeframe_minutes: int


def after_exit_window(exit_time: datetime, timeframe_minutes: int) -> timedelta:
    return timedelta(minutes=timeframe_minutes * AFTER_EXIT_CANDLES)


def candle_window(trade: TradeInput, now: datetime) -> tuple[datetime, datetime] | None:
    """The 5-minute candle range one trade needs: entry to exit plus the after-exit window
    (an open trade: entry to now). ``None`` when the trade cannot be analysed."""

    if not 0 < trade.timeframe_minutes <= MAX_TIMEFRAME_MINUTES:
        return None
    start = _floor(trade.entry_time)
    if trade.exit_time is None:
        end = _floor(now)
    else:
        end = _floor(
            min(now, trade.exit_time + after_exit_window(trade.exit_time, trade.timeframe_minutes))
        )
    return (start, end) if end > start else None


def _floor(value: datetime) -> datetime:
    step = timedelta(minutes=_PATH_MINUTES)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return value - (value - epoch) % step


def merge_windows(
    windows: Sequence[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Overlapping or touching windows joined, so a coin's candles are read once."""

    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _unavailable(reason: str) -> dict[str, Any]:
    return {"status": "unavailable", "reason": reason}


def _r(value: Decimal) -> float:
    return float(value.quantize(_Q))


def analyse_trade(trade: TradeInput, path: Sequence[Candle], *, now: datetime) -> dict[str, Any]:
    """The "where would it have been better" numbers of one trade (see module docstring)."""

    if trade.stop is None:
        return _unavailable("no_stop")
    long = trade.direction is TradeDirection.LONG
    sign = Decimal(1) if long else Decimal(-1)
    entry = trade.entry_price
    risk = (entry - trade.stop) * sign
    if risk <= 0:
        return _unavailable("stop_not_beyond_entry")
    if not 0 < trade.timeframe_minutes <= MAX_TIMEFRAME_MINUTES:
        return _unavailable("timeframe_not_supported")
    ordered = sorted(path, key=lambda c: c.interval_start)
    closed = trade.exit_time is not None
    trade_end = trade.exit_time if trade.exit_time is not None else now
    inside = [
        c for c in ordered if c.interval_end > trade.entry_time and c.interval_start < trade_end
    ]
    if not inside:
        return _unavailable("no_candles")

    def favour(c: Candle) -> Decimal:
        return ((c.high - entry) if long else (entry - c.low)) / risk

    def adverse(c: Candle) -> Decimal:
        return ((entry - c.low) if long else (c.high - entry)) / risk

    def reaches(c: Candle, price: Decimal) -> bool:
        return c.high >= price if long else c.low <= price

    after: list[Candle] = []
    expected_after = 0
    if trade.exit_time is not None:
        limit = trade.exit_time + after_exit_window(trade.exit_time, trade.timeframe_minutes)
        after = [
            c for c in ordered if c.interval_start >= trade.exit_time and c.interval_end <= limit
        ]
        expected_after = AFTER_EXIT_CANDLES * trade.timeframe_minutes // _PATH_MINUTES

    targets = [(label, price) for label, price in trade.targets if (price - entry) * sign > 0]
    target_rows: list[dict[str, Any]] = []
    tp1_inside: int | None = None
    tp1_after: int | None = None
    for position, (label, price) in enumerate(targets):
        during = next((i for i, c in enumerate(inside) if reaches(c, price)), None)
        later = (
            next((i for i, c in enumerate(after) if reaches(c, price)), None)
            if during is None
            else None
        )
        if position == 0:
            tp1_inside, tp1_after = during, later
        if during is not None:
            when = "during"
        elif later is not None:
            when = "after_exit"
        else:
            when = "not_reached"
        target_rows.append(
            {
                "label": label,
                "price": str(price),
                "r": _r((price - entry) * sign / risk),
                "reached": when,
                "reached_at": None if later is None else after[later].interval_start.isoformat(),
            }
        )

    mfe = max(Decimal(0), *(favour(c) for c in inside))
    mae_window = inside if tp1_inside is None else inside[: tp1_inside + 1]
    mae = max(Decimal(0), *(adverse(c) for c in mae_window))

    result: dict[str, Any] = {
        "status": "ok",
        "reason": None,
        "mfe_r": _r(mfe),
        "mae_r": _r(-mae),
        "targets": target_rows,
        "after_exit": None,
        "wider_stop": None,
        "ran_further_r": None,
    }
    if not closed or trade.exit_price is None or trade.exit_time is None:
        return result

    exit_r = (trade.exit_price - entry) * sign / risk
    after_best = max((favour(c) for c in after), default=None)
    after_worst = max((adverse(c) for c in after), default=None)
    # An exit inside a candle leaves the window one 5-minute candle short at the start.
    candles_seen = min(
        AFTER_EXIT_CANDLES, -(-len(after) * _PATH_MINUTES // trade.timeframe_minutes)
    )
    result["after_exit"] = {
        "candles": candles_seen,
        "complete": len(after) >= expected_after - 1,
        "best_r": None if after_best is None else _r(after_best),
        "worst_r": None if after_worst is None else _r(-after_worst),
    }
    if exit_r > 0 and after_best is not None:
        result["ran_further_r"] = _r(max(Decimal(0), after_best - exit_r))
    if exit_r < 0:
        result["wider_stop"] = _wider_stop(
            entry=entry,
            sign=sign,
            risk=risk,
            targets=targets,
            inside=inside,
            after=after,
            tp1_inside=tp1_inside,
            tp1_after=tp1_after,
            adverse=adverse,
        )
    return result


def _wider_stop(
    *,
    entry: Decimal,
    sign: Decimal,
    risk: Decimal,
    targets: Sequence[tuple[str, Decimal]],
    inside: Sequence[Candle],
    after: Sequence[Candle],
    tp1_inside: int | None,
    tp1_after: int | None,
    adverse: Callable[[Candle], Decimal],
) -> dict[str, Any]:
    if max(adverse(c) for c in inside) < 1:
        return {"status": "closed_before_stop"}
    if not targets:
        return {"status": "no_target"}
    if tp1_inside is not None:
        return {"status": "tp1_reached_before_exit"}
    if tp1_after is None:
        return {"status": "tp1_not_reached"}
    deepest = max(adverse(c) for c in [*inside, *after[: tp1_after + 1]])
    # A stop is hit when price touches it, so the stop must sit strictly beyond the worst touch.
    stop_r = ((deepest * 100).to_integral_value(rounding=ROUND_FLOOR) + 1) / 100
    tp1_r = (targets[0][1] - entry) * sign / risk
    return {
        "status": "found",
        "stop_r": _r(stop_r),
        "stop_price": str(entry - sign * stop_r * risk),
        "tp1_r_at_wider_stop": _r(tp1_r / stop_r),
        "tp1_r_at_planned_stop": _r(tp1_r),
    }


# --------------------------------------------------------------------------- summary


def _class(trade: Mapping[str, Any]) -> str | None:
    """win / loss / breakeven from net P&L, else from R; None while open or unknown."""

    if trade["status"] != "closed":
        return None
    pnl = trade.get("net_pnl")
    value = Decimal(str(pnl)) if pnl is not None else None
    if value is None and trade.get("r") is not None:
        value = Decimal(str(trade["r"]))
    if value is None:
        return None
    return "win" if value > 0 else "loss" if value < 0 else "breakeven"


def _bucket(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    classes = [_class(t) for t in rows]
    pnls = [Decimal(str(t["net_pnl"])) for t in rows if t.get("net_pnl") is not None]
    rs = [Decimal(str(t["r"])) for t in rows if t.get("r") is not None]
    return {
        "trades": len(rows),
        "wins": classes.count("win"),
        "losses": classes.count("loss"),
        "open": sum(1 for t in rows if t["status"] == "open"),
        "total_r": _r(sum(rs, Decimal(0))),
        "net_pnl": str(sum(pnls, Decimal(0)).quantize(_Q)) if pnls else None,
    }


def summarize_week(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts, R, per-strategy and per-coin rows, average MFE / MAE and the loser split."""

    whats = [t["what_if"] for t in trades if (t.get("what_if") or {}).get("status") == "ok"]
    losers = [
        t for t in trades if _class(t) == "loss" and (t.get("what_if") or {}).get("status") == "ok"
    ]
    never = sum(1 for t in losers if Decimal(str(t["what_if"]["mfe_r"])) < IN_PROFIT_R)

    def average(key: str) -> float | None:
        values = [Decimal(str(w[key])) for w in whats]
        return _r(sum(values, Decimal(0)) / len(values)) if values else None

    def grouped(field: str) -> list[dict[str, Any]]:
        groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for t in trades:
            groups[str(t[field])].append(t)
        return [{"name": name, **_bucket(rows)} for name, rows in sorted(groups.items())]

    return {
        **_bucket(trades),
        "analysed": len(whats),
        "avg_mfe_r": average("mfe_r"),
        "avg_mae_r": average("mae_r"),
        "losers_analysed": len(losers),
        "losers_never_in_profit": never,
        "losers_in_profit_then_reversed": len(losers) - never,
        "by_strategy": grouped("strategy"),
        "by_coin": grouped("symbol"),
    }
