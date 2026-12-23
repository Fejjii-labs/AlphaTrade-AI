"""Execution cost model: slippage and perpetual funding (research backtests)."""

from __future__ import annotations

import pytest
from execution_costs import (
    DEFAULT_SLIPPAGE_BPS,
    HOUR_MS,
    ExecutionCosts,
    funding_cost_r,
    funding_times_between,
    net_trade_r,
    slipped_price,
)

T0 = 1_767_225_600_000  # 2026-01-01 00:00 UTC, an 8h funding boundary


def test_default_slippage_is_five_bps_per_side():
    assert DEFAULT_SLIPPAGE_BPS == 5.0
    assert ExecutionCosts().slippage_bps == 5.0


def test_zero_slippage_leaves_every_price_unchanged():
    for sign in (1, -1):
        for side in ("entry", "stop", "target", "market_exit"):
            assert slipped_price(100.0, sign, side, 0.0) == 100.0


EXPECTED = {
    # sign, side: price after 5 bps
    (1, "entry"): 100.05,
    (-1, "entry"): 99.95,
    (1, "stop"): 99.95,
    (-1, "stop"): 100.05,
    (1, "market_exit"): 99.95,
    (-1, "market_exit"): 100.05,
    (1, "target"): 100.0,  # resting reduce-only limit: fills at its price
    (-1, "target"): 100.0,
}


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_slippage_is_adverse_and_sign_aware(key):
    sign, side = key
    assert slipped_price(100.0, sign, side, 5.0) == pytest.approx(EXPECTED[key])


def test_stop_slippage_multiplier_doubles_stop_exits_only():
    assert slipped_price(100.0, 1, "stop", 5.0, stop_multiplier=2.0) == pytest.approx(99.90)
    assert slipped_price(100.0, -1, "stop", 5.0, stop_multiplier=2.0) == pytest.approx(100.10)
    assert slipped_price(100.0, 1, "entry", 5.0, stop_multiplier=2.0) == pytest.approx(100.05)


def test_negative_slippage_is_rejected():
    with pytest.raises(ValueError):
        slipped_price(100.0, 1, "entry", -1.0)


def test_funding_times_are_eight_hour_boundaries_after_entry_up_to_exit():
    # entered 01:00, exited 17:00 -> pays 08:00 and 16:00 only
    assert funding_times_between(T0 + HOUR_MS, T0 + 17 * HOUR_MS) == [T0 + 8 * HOUR_MS, T0 + 16 * HOUR_MS]
    # entering exactly on a boundary does not pay that settlement
    assert funding_times_between(T0 + 8 * HOUR_MS, T0 + 9 * HOUR_MS) == []
    # exiting exactly on a boundary pays it
    assert funding_times_between(T0 + 7 * HOUR_MS, T0 + 8 * HOUR_MS) == [T0 + 8 * HOUR_MS]
    # held under 8h without crossing a boundary: nothing
    assert funding_times_between(T0 + HOUR_MS, T0 + 7 * HOUR_MS) == []


def test_zero_funding_rate_costs_nothing():
    fills = [(T0 + 20 * HOUR_MS, 1.0)]
    assert funding_cost_r(1, 100.0, 1.0, T0, fills, rate=0.0) == 0.0
    assert funding_cost_r(-1, 100.0, 1.0, T0, fills, series=None, rate=0.0) == 0.0


def test_constant_funding_long_pays_short_receives_when_rate_positive():
    fills = [(T0 + 17 * HOUR_MS, 1.0)]  # two settlements: 08:00 and 16:00
    long_cost = funding_cost_r(1, 100.0, 2.0, T0 + HOUR_MS, fills, rate=0.0001)
    short_cost = funding_cost_r(-1, 100.0, 2.0, T0 + HOUR_MS, fills, rate=0.0001)
    # 2 settlements * 0.01% * 100 notional / 2 risk per unit = 0.01R
    assert long_cost == pytest.approx(0.01)
    assert short_cost == pytest.approx(-0.01)


def test_negative_funding_rate_reverses_who_pays():
    fills = [(T0 + 9 * HOUR_MS, 1.0)]
    assert funding_cost_r(1, 100.0, 1.0, T0, fills, rate=-0.0002) == pytest.approx(-0.02)
    assert funding_cost_r(-1, 100.0, 1.0, T0, fills, rate=-0.0002) == pytest.approx(0.02)


def test_funding_series_charges_only_the_open_fraction():
    # TP1 closes 15% at 07:00; settlements 08:00 (0.85 open) and 16:00 (0.85 open)
    series = ([T0 + 8 * HOUR_MS, T0 + 16 * HOUR_MS, T0 + 24 * HOUR_MS], [0.0001, 0.0003, 0.0002])
    fills = [(T0 + 7 * HOUR_MS, 0.15), (T0 + 20 * HOUR_MS, 0.85)]
    cost = funding_cost_r(1, 100.0, 1.0, T0 + HOUR_MS, fills, series=series)
    assert cost == pytest.approx((0.0001 + 0.0003) * 0.85 * 100.0)


def test_funding_series_uses_its_own_settlement_times():
    series = ([T0 + 4 * HOUR_MS, T0 + 12 * HOUR_MS], [0.0002, 0.0002])  # 4h funding coin
    fills = [(T0 + 13 * HOUR_MS, 1.0)]
    assert funding_cost_r(1, 100.0, 1.0, T0, fills, series=series) == pytest.approx(0.04)


def test_net_trade_r_subtracts_fees_slippage_and_funding():
    out = net_trade_r(gross_r=0.50, fees_r=0.12, slippage_r=0.10, funding_r=0.03)
    assert out == pytest.approx(0.25)
    assert net_trade_r(gross_r=0.50, fees_r=0.12, slippage_r=0.0, funding_r=0.0) == pytest.approx(0.38)
