"""Sample Telegram trade messages for the guest demo (made-up trade, real message format).

One fictional demo trade, HYPE long (Nested Continuation 1h), told through the messages the
bot sends: trade opened, TP1 hit with the stop moved to break-even, TP2 hit, and the trade
closed. Each text comes from the formatter the live bot uses, so the demo shows the real
layout ($ next to every R). Nothing here reads the database, an exchange or Telegram, and
nothing is sent. The output is identical on every call.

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
from app.services.demo_ladder_telegram import LadderUpdate, format_demo_ladder_update_text
from app.services.demo_trade_telegram import (
    format_demo_trade_closed_text,
    format_demo_trade_opened_text,
)
from app.services.partial_exits.ladder import ExitLadder, ExitLeg
from app.services.partial_exits.position import (
    BREAKEVEN_MOVE_KEY,
    ExitFill,
    PositionExitState,
    StopMove,
    open_position_state,
    rebuild_position_state,
)

TELEGRAM_SAMPLE_FILE = "frontend/src/lib/guest-demo/telegram-samples.json"

_SYMBOL = "HYPEUSDT"
_STRATEGY = "Nested Continuation"
_TIMEFRAME = "1h"
_LONG = TradeDirection.LONG
_ENTRY = Decimal("31.20")
_STOP = Decimal("30.60")
_QTY = Decimal("80")
_TARGETS = ((Decimal("31.65"), Decimal("24")), (Decimal("32.40"), Decimal("40")))
_RUNNER = Decimal("16")
_OPENED = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
_TP1_AT = _OPENED + timedelta(minutes=95)
_TP2_AT = _OPENED + timedelta(hours=6, minutes=10)
_CLOSED = _OPENED + timedelta(hours=11, minutes=40)
_RUNNER_EXIT = Decimal("32.55")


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
        tick_size=Decimal("0.001"),
        cost_per_unit=Decimal("0.02"),
    )


def _fill(order: int, at: datetime) -> ExitFill:
    price, qty = _TARGETS[order - 1]
    return ExitFill(f"tp{order}", "target", order, qty, price, at)


def _update_texts() -> tuple[str, str]:
    base = _opened_state()
    tp1 = _fill(1, _TP1_AT)
    breakeven = StopMove(BREAKEVEN_MOVE_KEY, "breakeven", _STOP, _ENTRY, _TP1_AT, True)
    after_tp1 = rebuild_position_state(base, fills=(tp1,), stop_moves=(breakeven,))
    tp2 = _fill(2, _TP2_AT)
    after_tp2 = rebuild_position_state(after_tp1, fills=(tp2,), stop_moves=())
    kwargs: dict[str, Any] = {"symbol": _SYMBOL, "strategy": _STRATEGY, "timeframe": _TIMEFRAME}
    first = LadderUpdate(fills=(tp1,), stop_move=breakeven, state=after_tp1, event_keys=())
    second = LadderUpdate(fills=(tp2,), stop_move=None, state=after_tp2, event_keys=())
    return (
        format_demo_ladder_update_text(first, **kwargs),
        format_demo_ladder_update_text(second, **kwargs),
    )


def telegram_samples() -> list[dict[str, str]]:
    """The four messages, oldest first: ``kind``, ``at`` (ISO UTC) and ``text``."""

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
    tp1, tp2 = _update_texts()
    # The whole trade's net exit price: the size-weighted average of the three exits.
    average_exit = (
        sum((price * qty for price, qty in _TARGETS), Decimal(0)) + _RUNNER_EXIT * _RUNNER
    ) / _QTY
    closed = format_demo_trade_closed_text(
        symbol=_SYMBOL,
        strategy=_STRATEGY,
        timeframe=_TIMEFRAME,
        direction=_LONG,
        exit_reason="trailing_stop",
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
        {"kind": "update", "at": _TP1_AT.isoformat(), "text": tp1},
        {"kind": "update", "at": _TP2_AT.isoformat(), "text": tp2},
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
