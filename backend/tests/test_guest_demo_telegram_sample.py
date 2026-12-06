"""The guest demo's sample Telegram trade messages: committed copy and real formats."""

from __future__ import annotations

import json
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
    assert [m["kind"] for m in messages] == ["opened", "update", "update", "closed"]
    assert [m["at"] for m in messages] == sorted(m["at"] for m in messages)
    opened, tp1, tp2, closed = (m["text"] for m in messages)
    assert opened.startswith("🟢 Demo trade opened: HYPE long")
    assert "0.75R ≈ +$" in opened
    assert tp1.startswith("🎯 TP1 hit: HYPE long") and "Stop moved to break-even" in tp1
    assert tp2.startswith("🎯 TP2 hit: HYPE long") and "runner trails the stop" in tp2
    assert closed.startswith("✅ Demo trade closed: HYPE long (win)")
    assert "after fees (+" in closed


def test_samples_are_deterministic_and_carry_no_ids_or_risk_percent() -> None:
    assert telegram_samples() == telegram_samples()
    text = json.dumps(telegram_samples(), ensure_ascii=False)
    assert "% of equity" not in text
    for marker in ("blofin", "order", "chat_id", "token"):
        assert marker not in text.lower()
