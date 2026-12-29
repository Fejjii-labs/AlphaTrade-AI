from __future__ import annotations

import numpy as np
import pytest

import cost_rerun as cr
from bt3y_common import Minutes, simulate


def test_max_dd_and_streak():
    assert cr.max_dd([1, -2, -1, 4, -1]) == 3
    assert cr.max_dd([-2, 1]) == 2
    assert cr.losing_streak([-1, -1, 0.5, -1, -1, -1, 2]) == 3


def test_summary_parts_and_shares():
    rows = [cr.trade("A", 0, 10, 3.0, 0.2, 0.2, 0.1), cr.trade("B", 5, 20, 0.6, 0.1, 0.0, 0.0)]
    s = cr.summary(rows)
    assert s["net_r"] == pytest.approx(3.0)
    assert s["coins"]["A"]["share"] == pytest.approx(2.5 / 3)
    assert s["win_rate"] == 1.0
    assert cr.summary([cr.trade("A", 0, 1, -1, 0, 0, 0)])["coins"]["A"]["share"] is None
    assert cr.at_slippage(rows, 10)[0]["net_r"] == pytest.approx(2.3)


def test_one_per_coin():
    rows = [cr.trade("A", 0, 10, 1, 0, 0, 0), cr.trade("A", 5, 12, 1, 0, 0, 0),
            cr.trade("A", 10, 15, 1, 0, 0, 0), cr.trade("B", 5, 6, 1, 0, 0, 0)]
    assert len(cr.one_per_coin(rows)) == 3


def _minutes(prices):
    m = Minutes.__new__(Minutes)
    a = np.array(prices, dtype=float)
    m.t0, m.n, m.o, m.h, m.l, m.c, m.last_close = 0, len(a), a, a, a, a, float(a[-1])
    return m


def test_cost_fills_matches_builtin_slippage_and_funding():
    m = _minutes([100, 100, 98, 98])
    bars = {"t": np.array([0]), "h": np.array([100.0]), "l": np.array([98.0])}
    lad, fund = [(104.0, 1.0)], ([60000], [0.001])
    kw = dict(be=False, trail=None)
    res = simulate(m, bars, "1h", 1, 0, 100.0, 98.0, lad, funding=fund, **kw)
    ref = simulate(m, bars, "1h", 1, 0, 100.0, 98.0, lad, slip_bps=5, **kw)
    gross, fees, slip, f = cr.cost_fills(1, 100.0, 98.0, 0, res, lad, fund, end_ms=240000)
    assert gross == pytest.approx(-1.0)
    assert slip == pytest.approx(res["gross_r"] - ref["gross_r"])
    assert f == pytest.approx(-res["fund_r"])
    assert fees == pytest.approx(198 * 0.0006 / 2)


def test_cost_fills_end_of_data_is_market_exit():
    m = _minutes([100, 101])
    bars = {"t": np.array([0]), "h": np.array([101.0]), "l": np.array([100.0])}
    lad = [(104.0, 1.0)]
    res = simulate(m, bars, "1h", 1, 0, 100.0, 98.0, lad, be=False, trail=None, maker=True)
    slip = cr.cost_fills(1, 100.0, 98.0, 0, res, lad, ([], []), limit_entry=True, end_ms=120000)[2]
    assert slip == pytest.approx(101 * 0.0005 / 2)


def _leg(net, entry, exit_, ok=True):
    return {"gross_r": net + 0.1, "net_r": net, "slippage_r": 0.1, "funding_r": 0.0, "risk_pct": 2.0,
            "entry_at": entry, "exit_at": exit_, "docb": {"live_ok": ok}}


def test_dline_split_halves_and_overlap():
    t = [f"2025-01-0{d}T00:00:00+00:00" for d in range(1, 6)]
    base = {"symbol": "A", "timeframe": "1h", "direction": "long", "docb": {"live_ok": True}}
    rows = [{**base, "breakout": _leg(2.0, t[0], t[1]), "retest": _leg(4.0, t[0], t[3])},
            {**base, "breakout": _leg(1.0, t[2], t[3]), "retest": None},
            {**base, "breakout": _leg(2.0, t[3], t[4]), "retest": _leg(9.0, t[3], t[4], ok=False)}]
    out = cr.dline_split(rows, ("1h",), 1.0)
    assert [r["gross_r"] for r in out] == pytest.approx([3.1, 1.05])
    assert out[0]["exit_ms"] == cr.ms(t[3])


def test_bootstrap_dd():
    assert cr.bootstrap_dd([-1.0] * 10, 7, sims=20)["p95"] == 7
    res = cr.bootstrap_dd([-1.0, 2.0] * 10, 50, shift_to=0.15, pass_at=0.15, sims=500)
    assert 0 < res["kept"] < 1 and res["p50"] <= res["p95"]


def test_dline_chunks_cover_once():
    from cost_rerun_dline import chunks
    c = chunks(3200, 1500, 1000)
    assert c == [(0, 0, 1500), (500, 1500, 3000), (2000, 3000, 3200)]
