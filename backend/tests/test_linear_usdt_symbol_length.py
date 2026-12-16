"""Two-letter coins (OP) are valid linear USDT perpetuals; non-USDT and missing bases still fail."""

from __future__ import annotations

import pytest

from app.market_contracts.errors import WrongInstrumentError
from app.market_contracts.identity import binance_usdm_perpetual, require_linear_usdt_symbol


@pytest.mark.parametrize(
    ("raw", "base"),
    [("OPUSDT", "OP"), ("opusdt", "OP"), ("BTCUSDT", "BTC"), ("1000PEPEUSDT", "1000PEPE")],
)
def test_accepts_short_and_normal_bases(raw: str, base: str) -> None:
    assert require_linear_usdt_symbol(raw) == (raw.upper(), base)


def test_two_letter_coin_builds_an_identity() -> None:
    assert binance_usdm_perpetual("OPUSDT").provider_symbol == "OPUSDT"


@pytest.mark.parametrize("raw", ["USDT", "XUSDT", "OPUSDC", "OP-USDT", "BTCUSD", "A" * 17 + "USDT"])
def test_rejects_non_linear_or_missing_base(raw: str) -> None:
    with pytest.raises(WrongInstrumentError):
        require_linear_usdt_symbol(raw)
