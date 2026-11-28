"""C1a: trader-facing display names for setups, candidates and journal trades."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.db.strategy_brain import BrainSetupRow
from app.main import create_app
from app.schemas.common import TradeDirection
from app.schemas.journal_trades import JournalTradeRead
from app.services.display_names import family_label, strategy_label, strip_internal_tokens
from app.strategy_brain.service import setup_view

UUID_OR_HASH = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}|[0-9a-f]{32,}")
# Any standalone hex run of 10+ characters is an internal id or hash (28 Nov 2026).
HEX_TOKEN = re.compile(r"\b[0-9a-fA-F]{10,}\b")
AT = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


def test_strategy_label_joins_parts_and_skips_missing_ones() -> None:
    assert strategy_label(
        family="nested", symbol="btcusdt", direction=TradeDirection.LONG, timeframe="15m"
    ) == ("Nested · BTC long · 15m")
    assert strategy_label(None, symbol="ETHUSDT", direction="short") == "ETH short"
    assert strategy_label("  ", symbol="", direction=None, timeframe="") == ""


STORED_NAMES = [
    ("D-line BTCUSDT short 30m c0b13a09802b", "D-line · BTC short · 30m"),
    ("Nested TAOUSDT short 15m a68ae8e5a20c", "Nested · TAO short · 15m"),
    ("SFP ETHUSDT long 1h 49ae657c4173", "SFP · ETH long · 1h"),
    ("D-line BTCUSDT short 30m", "D-line · BTC short · 30m"),
    ("Nested ZECUSDT long 15m (2)", "Nested · ZEC long · 15m (2)"),
    ("Opening range 3fa85f64-5717-4562-b3fc-2c963f66afa6", "Opening range"),
    ("My breakout c0b13a09802b v2", "My breakout v2"),
    ("Opening range", "Opening range"),
]


@pytest.mark.parametrize(("stored", "expected"), STORED_NAMES)
def test_strategy_label_cleans_stored_names(stored: str, expected: str) -> None:
    label = strategy_label(stored)
    assert label == expected
    assert not HEX_TOKEN.search(label), label


def test_explicit_fields_win_and_custom_names_are_kept() -> None:
    assert (
        strategy_label("D-line BTCUSDT short 30m c0b13a09802b", direction="long", timeframe="1h")
        == "D-line · BTC long · 1h"
    )
    assert (
        strategy_label("My breakout", symbol="SOL-USDT", direction="short", timeframe="4h")
        == "My breakout · SOL short · 4h"
    )
    assert strip_internal_tokens("a  c0b13a09802b  b") == "a b"


def test_no_display_label_contains_a_long_hex_token() -> None:
    """Guard: every label the helper produces is free of 10+ character hex tokens."""
    for stored, _expected in STORED_NAMES:
        for kwargs in ({}, {"symbol": "BTCUSDT"}, {"family": "d_line", "symbol": "TAOUSDT"}):
            label = strategy_label(stored, **kwargs)
            assert not HEX_TOKEN.search(label), (stored, kwargs, label)


@pytest.mark.parametrize(
    ("family", "label"),
    [("nested_continuation", "Nested"), ("sfp", "SFP"), ("liquidity_sweep", "Liquidity sweep")],
)
def test_family_labels_are_plain_words(family: str, label: str) -> None:
    assert family_label(family) == label


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"timeframe": "15m", "direction": "long"}, "Nested · BTC long · 15m"),
        ({"family": "sfp", "timeframe": "1h", "direction": "short"}, "SFP · BTC short · 1h"),
        ({"timeframe": "4h"}, "Nested · BTC · 4h"),
    ],
)
def test_brain_setup_view_carries_display_name(payload: dict, expected: str) -> None:
    row = BrainSetupRow(
        id=uuid.UUID(int=710),
        organization_id=uuid.UUID(int=1),
        strategy_id=uuid.UUID(int=700),
        strategy_version_id=uuid.UUID(int=701),
        symbol="BTCUSDT",
        state="FORMING",
        observed_at=AT,
        expires_at=AT + timedelta(hours=1),
        payload={
            "evidence_close_at": AT.isoformat(),
            "required_evidence_max_age_bars": 2,
            "required_evidence": "AVAILABLE",
            **payload,
        },
    )
    # No linked journal trade, so the session is never touched.
    view = setup_view(None, row, now=AT)  # type: ignore[arg-type]
    assert view["display_name"] == expected
    assert not UUID_OR_HASH.search(view["display_name"])


def _trade(**overrides: object) -> JournalTradeRead:
    return JournalTradeRead.model_validate(
        {
            "id": uuid.uuid4(),
            "organization_id": uuid.uuid4(),
            "user_id": uuid.uuid4(),
            "source": "manual",
            "status": "open",
            "symbol": "BTCUSDT",
            "timeframe": "15m",
            "market_regime": "unknown",
            "direction": "long",
            "strategy_version_id": uuid.uuid4(),
            "created_at": AT,
            "updated_at": AT,
            **overrides,
        }
    )


def test_journal_trade_read_serializes_display_name() -> None:
    named = _trade(strategy_label="Nested").model_dump(mode="json")
    assert named["display_name"] == "Nested · BTC long · 15m"
    unnamed = _trade(direction="short", timeframe="1h").model_dump(mode="json")
    assert unnamed["display_name"] == "BTC short · 1h"
    hashed = _trade(strategy_label="D-line BTCUSDT short 30m c0b13a09802b").model_dump(mode="json")
    assert hashed["display_name"] == "D-line · BTC long · 15m"
    assert not HEX_TOKEN.search(hashed["display_name"])
    assert not UUID_OR_HASH.search(named["display_name"])


def test_display_name_is_in_the_published_contract() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    trade = next(
        schema
        for name, schema in schemas.items()
        if name.startswith("JournalTradeRead") and "display_name" in schema["properties"]
    )
    assert "display_name" in trade["required"]
    assert "display_name" in schemas["CanonicalCandidateRead"]["properties"]
