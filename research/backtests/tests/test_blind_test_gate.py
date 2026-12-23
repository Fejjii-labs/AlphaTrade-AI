"""Pre-registered blind-test promotion gate."""

from __future__ import annotations

import pytest
from blind_test_gate import BlindGateCriteria, evaluate_blind_gate


def trades(values_by_symbol: dict[str, list[float]]) -> list[dict]:
    out, k = [], 0
    for symbol, vals in values_by_symbol.items():
        for v in vals:
            out.append({"symbol": symbol, "net_r": v, "exit_at": f"2026-{1 + k // 28 % 12:02d}-{1 + k % 28:02d}T00:00"})
            k += 1
    return out


def spread(n: int, mean: float, symbols=("BTCUSDT", "ETHUSDT", "TAOUSDT", "ZECUSDT")) -> list[dict]:
    # alternate +1 and the value that gives the requested mean, spread evenly over coins
    by = {s: [] for s in symbols}
    for i in range(n):
        by[symbols[i % len(symbols)]].append(mean)
    return trades(by)


def test_default_criteria_are_the_preregistered_ones():
    c = BlindGateCriteria()
    assert c.min_trades == 50
    assert c.min_expectancy_r == pytest.approx(0.15)
    assert c.max_symbol_profit_share == pytest.approx(0.50)
    assert c.max_drawdown_r > 0


def test_passing_result_passes_every_check():
    res = evaluate_blind_gate(spread(80, 0.20))
    assert res.passed
    assert res.trades == 80
    assert res.expectancy_r == pytest.approx(0.20)
    assert res.failures == []


def test_too_few_blind_trades_fails():
    res = evaluate_blind_gate(spread(40, 0.30))
    assert not res.passed
    assert any("trades" in f for f in res.failures)


def test_expectancy_below_threshold_fails():
    res = evaluate_blind_gate(spread(80, 0.10))
    assert not res.passed
    assert any("expectancy" in f for f in res.failures)


def test_negative_expectancy_fails():
    res = evaluate_blind_gate(spread(80, -0.05))
    assert not res.passed


def test_single_coin_above_half_of_net_profit_fails():
    by = {"ETHUSDT": [0.5] * 40, "BTCUSDT": [0.1] * 20, "TAOUSDT": [0.1] * 20}
    res = evaluate_blind_gate(trades(by))
    # ETH 20R of 24R total = 83%
    assert res.top_symbol == "ETHUSDT"
    assert res.top_symbol_share == pytest.approx(20 / 24)
    assert not res.passed
    assert any("concentration" in f for f in res.failures)


def test_losing_coins_do_not_hide_concentration():
    by = {"ETHUSDT": [0.6] * 30, "BTCUSDT": [0.3] * 30, "ZECUSDT": [-0.2] * 20}
    res = evaluate_blind_gate(trades(by))
    # total net 18 + 9 - 4 = 23; ETH 18/23 = 78%
    assert res.top_symbol_share == pytest.approx(18 / 23)
    assert not res.passed


def test_drawdown_beyond_bound_fails():
    vals = [0.5] * 60 + [-1.0] * 25 + [0.6] * 30
    by = {"BTCUSDT": vals[::3], "ETHUSDT": vals[1::3], "TAOUSDT": vals[2::3]}
    rows = []
    for i, v in enumerate(vals):
        rows.append({"symbol": ["BTCUSDT", "ETHUSDT", "TAOUSDT"][i % 3], "net_r": v,
                     "exit_at": f"2026-01-01T{i:03d}"})
    res = evaluate_blind_gate(rows, BlindGateCriteria(max_drawdown_r=20.0))
    assert res.max_drawdown_r == pytest.approx(25.0)
    assert not res.passed
    assert any("drawdown" in f for f in res.failures)
    assert by  # silence unused


def test_drawdown_uses_exit_order_not_input_order():
    rows = [
        {"symbol": "BTCUSDT", "net_r": -5.0, "exit_at": "2026-01-03"},
        {"symbol": "ETHUSDT", "net_r": 3.0, "exit_at": "2026-01-01"},
        {"symbol": "TAOUSDT", "net_r": 3.0, "exit_at": "2026-01-02"},
    ]
    res = evaluate_blind_gate(rows)
    assert res.max_drawdown_r == pytest.approx(5.0)


def test_gate_is_deterministic_and_reports_each_check():
    rows = spread(80, 0.2)
    a, b = evaluate_blind_gate(rows), evaluate_blind_gate(list(reversed(rows)))
    assert a == b
    assert set(a.checks) == {"min_trades", "expectancy", "max_drawdown", "concentration"}


def test_empty_result_fails_closed():
    res = evaluate_blind_gate([])
    assert not res.passed and res.trades == 0


def test_missing_net_r_is_rejected():
    with pytest.raises(ValueError):
        evaluate_blind_gate([{"symbol": "BTCUSDT", "exit_at": "2026-01-01"}])
