"""Market-data switch messages in the owner's words: local time and plain reasons."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services.market_ban_visibility import MarketBanPublisher
from app.services.safety_alerts import _local_until, safety_alert_message

BANNED_BODY = (
    "Binance blocked this server for a while. Market data switched to Bybit, the backup "
    "source, and the Watcher keeps making paper decisions on Bybit data."
)


def test_the_switch_message_shows_local_time_and_a_plain_reason() -> None:
    text = safety_alert_message(
        code="market_source_failover_active",
        message=BANNED_BODY,
        fields={
            "status": "on_backup",
            "reason": "http_418",
            "source": "bybit_usdt_perpetual",
            "until": "2026-12-07T08:41:00+00:00",
        },
    )
    lines = text.splitlines()
    assert lines[0] == "⚠️ Market data switched to Bybit"
    until = [line for line in lines if line.startswith("Until: ")]
    assert len(until) == 1 and until[0].endswith("09:41 CET")  # a weekday may precede it
    assert "Reason: Binance blocked this server" in lines
    assert "Status: using the Bybit backup" in lines
    assert "418" not in text and "T08:41" not in text and "+00:00" not in text
    assert "http" not in text.lower()


def test_the_ban_message_without_a_backup_is_plain_too() -> None:
    text = safety_alert_message(
        code="market_data_banned",
        message="Binance blocked this server. No backup source is set up.",
        fields={
            "status": "banned",
            "reason": "http_418",
            "source": "binance_usdm",
            "until": "2026-12-07T08:41:00+00:00",
        },
    )
    assert "Status: blocked" in text and "Reason: Binance blocked this server" in text
    assert "418" not in text and "T08:41" not in text


@pytest.mark.parametrize(
    ("value", "now", "expected"),
    [
        ("2026-12-07T08:41:00+00:00", datetime(2026, 12, 7, 7, 0, tzinfo=UTC), "09:41 CET"),
        ("2026-12-08T08:41:00+00:00", datetime(2026, 12, 7, 7, 0, tzinfo=UTC), "Tue 09:41 CET"),
        ("2026-07-07T08:41:00+00:00", datetime(2026, 7, 7, 7, 0, tzinfo=UTC), "10:41 CEST"),
        ("2026-12-07T08:41:00", datetime(2026, 12, 7, 7, 0, tzinfo=UTC), "09:41 CET"),
        ("soon", datetime(2026, 12, 7, 7, 0, tzinfo=UTC), "soon"),
    ],
)
def test_local_until(value: str, now: datetime, expected: str) -> None:
    assert _local_until(value, now=now) == expected


def test_publisher_texts_carry_no_status_code_or_ip_talk() -> None:
    import inspect

    from app.services import market_ban_visibility

    source = inspect.getsource(market_ban_visibility)
    assert "HTTP 418" not in source and "banned this worker" not in source
    assert MarketBanPublisher is not None
