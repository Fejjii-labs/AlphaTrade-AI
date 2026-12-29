"""Regression: backend v2 backtester must count slippage once per side.

Slippage is applied to the fill prices (entry fill and exit fill are both moved
adversely). Before the fix, `_build_trade_record` also subtracted the same
slippage amount from net PnL, so every trade paid slippage twice.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.schemas.common import BacktestSplitLabel, TradeDirection
from app.services.backtest_engine_service import BacktestEngineService, _OpenTrade

SLIP_BPS = Decimal("5")
SLIP_RATE = SLIP_BPS / Decimal("10000")


def _open_trade(
    direction: TradeDirection, raw_entry: Decimal, stop: Decimal, size: Decimal
) -> _OpenTrade:
    """Mirror the engine's entry fill: adverse slippage on the raw entry price."""
    slip = raw_entry * SLIP_RATE
    fill = raw_entry + slip if direction == TradeDirection.LONG else raw_entry - slip
    return _OpenTrade(
        direction=direction,
        entry_time=datetime(2024, 1, 1, tzinfo=UTC),
        entry_price=fill,
        stop_loss=stop,
        size=size,
        risk_per_unit=abs(raw_entry - stop),
        tp_levels=[],
        tp_hit=0,
        use_runner=False,
        rule_notes="",
        entry_fees=Decimal("0"),
        entry_slippage=slip * size,
        entry_idx=0,
        mfe_price=fill,
        mae_price=fill,
    )


def _close(trade: _OpenTrade, exit_price: Decimal, fee_rate: Decimal = Decimal("0")):
    engine = BacktestEngineService.__new__(BacktestEngineService)
    return BacktestEngineService._build_trade_record(
        engine,
        trade,
        exit_time=datetime(2024, 1, 2, tzinfo=UTC),
        exit_price=exit_price,
        exit_reason="take_profit_1",
        tp_status="tp1",
        fee_rate=fee_rate,
        slip_rate=SLIP_RATE,
        split_label=BacktestSplitLabel.IN_SAMPLE,
        split_index=0,
        sequence=0,
    )


def test_long_slippage_counted_once_per_side() -> None:
    # Long: raw entry 100, stop 98 (risk 2/unit), size 2, raw exit 104, 5 bps/side.
    # Entry fill 100.05, exit fill 104 * (1 - 0.0005) = 103.948.
    # Gross (slipped) = (103.948 - 100.05) * 2 = 7.796
    # Slippage once per side = 0.05 * 2 + 0.052 * 2 = 0.204 (already inside gross).
    # Expected net = 7.796; the double count gave 7.796 - 0.204 = 7.592.
    trade = _open_trade(TradeDirection.LONG, Decimal("100"), Decimal("98"), Decimal("2"))
    record, pnl = _close(trade, Decimal("104"))

    assert record.entry_price == Decimal("100.05")
    assert record.exit_price == Decimal("103.948")
    assert record.slippage_cost == Decimal("0.204")
    assert record.gross_pnl == Decimal("7.796")
    assert record.net_pnl == Decimal("7.796")
    assert pnl == Decimal("7.796")
    # In R: risk = 2 * 2 = 4 -> 1.949 R (double count: 1.898 R).
    assert record.net_pnl / (trade.risk_per_unit * trade.size) == Decimal("1.949")


def test_short_slippage_counted_once_per_side() -> None:
    # Short: raw entry 100, stop 102, size 1, raw exit 96, 5 bps/side.
    # Entry fill 99.95, exit fill 96 * (1 + 0.0005) = 96.048.
    # Gross (slipped) = (99.95 - 96.048) * 1 = 3.902
    # Slippage once per side = 0.05 + 0.048 = 0.098. Expected net = 3.902
    # (double count: 3.804).
    trade = _open_trade(TradeDirection.SHORT, Decimal("100"), Decimal("102"), Decimal("1"))
    record, pnl = _close(trade, Decimal("96"))

    assert record.entry_price == Decimal("99.95")
    assert record.exit_price == Decimal("96.048")
    assert record.slippage_cost == Decimal("0.098")
    assert record.gross_pnl == Decimal("3.902")
    assert record.net_pnl == Decimal("3.902")
    assert pnl == Decimal("3.902")


def test_fees_and_funding_still_deducted_once() -> None:
    # Same long as above with 4 bps fees per side:
    # entry fee = 100.05 * 2 * 0.0004 = 0.08004
    # exit fee = 103.948 * 2 * 0.0004 = 0.0831584
    # net = 7.796 - 0.1631984 - 0.01 funding = 7.6228016
    trade = _open_trade(TradeDirection.LONG, Decimal("100"), Decimal("98"), Decimal("2"))
    trade.funding_cost = Decimal("0.01")
    trade.entry_fees = trade.entry_price * trade.size * Decimal("4") / Decimal("10000")
    record, _ = _close(trade, Decimal("104"), fee_rate=Decimal("4") / Decimal("10000"))
    assert record.fees == Decimal("0.1631984")
    assert record.net_pnl == Decimal("7.6228016")


@pytest.mark.parametrize("direction", [TradeDirection.LONG, TradeDirection.SHORT])
def test_net_equals_gross_minus_fees_minus_funding(direction: TradeDirection) -> None:
    stop = Decimal("98") if direction == TradeDirection.LONG else Decimal("102")
    exit_price = Decimal("104") if direction == TradeDirection.LONG else Decimal("96")
    trade = _open_trade(direction, Decimal("100"), stop, Decimal("3"))
    trade.entry_fees = trade.entry_price * trade.size * Decimal("4") / Decimal("10000")
    record, _ = _close(trade, exit_price, fee_rate=Decimal("4") / Decimal("10000"))
    assert record.net_pnl == record.gross_pnl - record.fees - record.funding_cost
