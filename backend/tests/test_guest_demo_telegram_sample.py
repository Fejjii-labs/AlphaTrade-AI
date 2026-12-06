"""The guest demo's sample Telegram trade messages: committed copy and real formats."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

from app.services.guest_demo_telegram_sample import (
    TELEGRAM_SAMPLE_FILE,
    render,
    telegram_samples,
)

REPO = Path(__file__).resolve().parents[2]


def test_committed_telegram_samples_are_current() -> None:
    committed = (REPO / TELEGRAM_SAMPLE_FILE).read_text(encoding="utf-8")
    assert committed == render(), (
        "Stale Telegram samples: python -m app.services.guest_demo_telegram_sample --write"
    )


def test_samples_tell_one_trade_in_order_with_dollars_next_to_r() -> None:
    messages = telegram_samples()
    kinds = ["opened", "target", "target", "stop", "stop", "runner", "closed"]
    assert [m["kind"] for m in messages] == kinds
    assert [m["at"] for m in messages] == sorted(m["at"] for m in messages)
    opened, tp1, tp2, trail1, trail2, runner, closed = (m["text"] for m in messages)
    assert opened.startswith("🟢 Demo trade opened: HYPE long")
    assert "0.75R ≈ +$" in opened
    assert tp1.startswith("🎯 TP1 hit: HYPE long") and "Stop moved to break-even" in tp1
    assert tp2.startswith("🎯 TP2 hit: HYPE long") and "runner trails the stop" in tp2
    assert trail1.startswith("🛡️ Stop trailed") and trail2.startswith("🛡️ Stop trailed")
    assert runner.startswith("🏁 Runner closed at the trailing stop")
    assert closed.startswith("✅ Demo trade closed: HYPE long (win)")
    assert "Exit: stop hit after a partial take-profit" in closed


def test_break_even_level_is_the_live_planners() -> None:
    """Entry plus the cost allowance on the tick, not the bare entry price."""

    tp1 = telegram_samples()[1]["text"]
    assert "Stop moved to break-even: 31.22" in tp1


def test_the_parts_add_up_to_the_close() -> None:
    """Each closed part's dollars, summed, equal the close result (to a cent of rounding)."""

    part = re.compile(r"Closed \d+% at [0-9.]+ · \+\$([0-9.]+)")
    texts = [m["text"] for m in telegram_samples()]
    parts = sum(Decimal(x) for text in texts[1:-1] for x in part.findall(text))
    match = re.search(r"Result: \+\$([0-9.]+) after fees", texts[-1])
    assert match is not None
    assert abs(parts - Decimal(match.group(1))) <= Decimal("0.01")


def test_samples_are_deterministic_and_carry_no_ids_or_risk_percent() -> None:
    assert telegram_samples() == telegram_samples()
    text = json.dumps(telegram_samples(), ensure_ascii=False)
    assert "% of equity" not in text
    for marker in ("blofin", "order", "chat_id", "token"):
        assert marker not in text.lower()
