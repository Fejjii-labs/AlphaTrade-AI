"""Sample Telegram trade messages for the guest demo (made-up trade, real message format).

One fictional demo trade, SOL long (Nested Continuation 1h), told through the messages the
bot sends: trade opened, TP1 hit with the stop moved to break-even, TP2 hit, the stop
trailing, the runner closing at the trailing stop, and the trade closed. The updates are
chosen by the live ``ladder_update`` (break-even level from the live planner, trailing moves
only past the live message threshold) and each text comes from the formatter the live bot
uses, so the demo shows the real layout ($ next to every R). Nothing here reads the
database, an exchange or Telegram, and nothing is sent. The output is identical on every call.

Write the committed copy with ``python -m app.services.guest_demo_telegram_sample --write``;
``tests/test_guest_demo_telegram_sample.py`` fails when it is stale.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.schemas.common import TradeDirection
from app.services.demo_ladder_telegram import (
    LadderUpdate,
    format_demo_ladder_update_text,
    ladder_update,
)
from app.services.demo_trade_telegram import (
    format_demo_trade_closed_text,
    format_demo_trade_opened_text,
)
from app.services.partial_exits.ladder import ExitLadder, ExitLeg
from app.services.partial_exits.position import (
    ExitFill,
    PositionExitState,
    StopMove,
    open_position_state,
    plan_breakeven_move,
    rebuild_position_state,
)

TELEGRAM_SAMPLE_FILE = "frontend/src/lib/guest-demo/telegram-samples.json"

_SYMBOL = "SOLUSDT"
_STRATEGY = "Nested Continuation"
_TIMEFRAME = "1h"
_LONG = TradeDirection.LONG
_ENTRY = Decimal("142.00")
_STOP = Decimal("139.30")
_QTY = Decimal("18")
_TARGETS = ((Decimal("144.03"), Decimal("5.4")), (Decimal("147.40"), Decimal("9")))
_RUNNER = Decimal("3.6")
_OPENED = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
_TP1_AT = _OPENED + timedelta(minutes=95)
_TP2_AT = _OPENED + timedelta(hours=6, minutes=10)
_TRAIL_1_AT = _OPENED + timedelta(hours=8)
_TRAIL_1 = Decimal("144.50")
_TRAIL_2_AT = _OPENED + timedelta(hours=10, minutes=15)
_CLOSED = _OPENED + timedelta(hours=11, minutes=40)
_RUNNER_EXIT = Decimal("147.90")


def _ladder() -> ExitLadder:
    legs = tuple(
        ExitLeg(order=i, kind="target", price=price, quantity=qty, source_orders=(i,))
        for i, (price, qty) in enumerate(_TARGETS, start=1)
    )
    runner = ExitLeg(order=3, kind="runner", price=None, quantity=_RUNNER, source_orders=(3,))
    return ExitLadder(position_quantity=_QTY, legs=(*legs, runner))


def _opened_state() -> PositionExitState:
    return open_position_state(
        ladder=_ladder(),
        direction=_LONG,
        entry_price=_ENTRY,
        initial_stop=_STOP,
        tick_size=Decimal("0.01"),
        cost_per_unit=Decimal("0.09"),
    )


def _fill(order: int, at: datetime) -> ExitFill:
    price, qty = _TARGETS[order - 1]
    return ExitFill(f"tp{order}", "target", order, qty, price, at)


def _trail(key: str, previous: Decimal, new: Decimal, at: datetime) -> StopMove:
    return StopMove(key, "trail", previous, new, at, True)


def _step(
    state: PositionExitState, fills: tuple[ExitFill, ...], moves: tuple[StopMove, ...]
) -> tuple[PositionExitState, LadderUpdate | None]:
    """One bot cycle: record the fills and stop moves, then the live update selection."""

    after = rebuild_position_state(state, fills=fills, stop_moves=moves)
    update = ladder_update(
        before_fill_ids=frozenset(f.fill_id for f in state.fills),
        before_move_keys=frozenset(m.key for m in state.stop_moves),  # as the live caller
        after=after,
    )
    return after, update


def _ladder_messages() -> list[tuple[str, datetime, str]]:
    """TP1 + break-even, TP2, two trailing moves and the runner exit, as the bot words them."""

    kwargs: dict[str, Any] = {"symbol": _SYMBOL, "strategy": _STRATEGY, "timeframe": _TIMEFRAME}
    state = _opened_state()
    tp1 = _fill(1, _TP1_AT)
    with_tp1 = rebuild_position_state(state, fills=(tp1,), stop_moves=())
    breakeven = plan_breakeven_move(with_tp1)  # the live level: entry plus costs, on the tick
    assert breakeven is not None
    first_trail = _trail("trail:1", breakeven.new_stop, _TRAIL_1, _TRAIL_1_AT)
    second_trail = _trail("trail:2", _TRAIL_1, _RUNNER_EXIT, _TRAIL_2_AT)
    runner = ExitFill("runner", "runner_stop", None, _RUNNER, _RUNNER_EXIT, _CLOSED)
    steps: list[tuple[str, datetime, tuple[ExitFill, ...], tuple[StopMove, ...]]] = [
        ("target", _TP1_AT, (tp1,), (breakeven,)),
        ("target", _TP2_AT, (_fill(2, _TP2_AT),), ()),
        ("stop", _TRAIL_1_AT, (), (first_trail,)),
        ("stop", _TRAIL_2_AT, (), (second_trail,)),
        ("runner", _CLOSED, (runner,), ()),
    ]
    out: list[tuple[str, datetime, str]] = []
    for kind, at, fills, moves in steps:
        state, update = _step(state, fills, moves)
        assert update is not None, kind
        out.append((kind, at, format_demo_ladder_update_text(update, **kwargs)))
    return out


def telegram_samples() -> list[dict[str, str]]:
    """The messages, oldest first: ``kind``, ``at`` (ISO UTC) and ``text``."""

    targets = [{"label": f"TP{i}", "price": str(p)} for i, (p, _q) in enumerate(_TARGETS, 1)]
    opened = format_demo_trade_opened_text(
        symbol=_SYMBOL,
        strategy=_STRATEGY,
        timeframe=_TIMEFRAME,
        direction=_LONG,
        entry_price=_ENTRY,
        stop_price=_STOP,
        targets=targets,
        quantity=_QTY,
        opened_at=_OPENED,
        target_quantities=[qty for _p, qty in _TARGETS],
    )
    # The whole trade's exit price: the size-weighted average of the three exits.
    average_exit = (
        sum((price * qty for price, qty in _TARGETS), Decimal(0)) + _RUNNER_EXIT * _RUNNER
    ) / _QTY
    closed = format_demo_trade_closed_text(
        symbol=_SYMBOL,
        strategy=_STRATEGY,
        timeframe=_TIMEFRAME,
        direction=_LONG,
        # As the governed demo close records a ladder trade: normal (TP) fills, then the stop.
        exit_reason="verified_blofin_demo_normal_sl",
        entry_price=_ENTRY,
        exit_price=average_exit.quantize(Decimal("0.001")),
        stop_price=_STOP,
        targets=targets,
        quantity=_QTY,
        opened_at=_OPENED,
        closed_at=_CLOSED,
    )
    return [
        {"kind": "opened", "at": _OPENED.isoformat(), "text": opened},
        *({"kind": k, "at": at.isoformat(), "text": t} for k, at, t in _ladder_messages()),
        {"kind": "closed", "at": _CLOSED.isoformat(), "text": closed},
    ]


def render() -> str:
    return json.dumps(telegram_samples(), indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":  # pragma: no cover - maintainer command
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: python -m app.services.guest_demo_telegram_sample --write")
    target = Path(__file__).resolve().parents[4] / TELEGRAM_SAMPLE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(), encoding="utf-8")
    print(f"wrote {target}")
