"""Replay maths on hand-computed fixtures (fees 0.06% per side, slippage in bps)."""

from __future__ import annotations

import pytest
from conftest import MIN, T0, flat_rows, make_market

import replay
from bt3y_common import TAKER

LONG, SHORT = 1, -1


def sim(mk, sign, entry, stop, ladder, **kw):
    kw.setdefault("stop_mode", "none")
    return replay.simulate(mk, "1h", sign, T0, entry, stop, ladder, **kw)


def fee(*legs):
    """Fees in price units: entry plus each (fraction, price) leg, all taker."""
    return sum(f * p for f, p in legs) * TAKER


def test_long_two_targets_full_size_exact_r():
    rows = flat_rows(3) + [(100, 101, 100, 101), (101, 102, 101, 102)] + flat_rows(5, 102)
    res = sim(make_market(rows), LONG, 100.0, 99.0, [(101.0, 0.5), (102.0, 0.5)])
    expected = (0.5 * 1 + 0.5 * 2 - fee((1, 100), (0.5, 101), (0.5, 102))) / 1.0
    assert res["net_r"] == pytest.approx(expected, abs=1e-9)
    assert res["hits"] == 2 and res["fund_r"] == 0.0


def test_short_is_the_mirror_of_long():
    rows = flat_rows(3) + [(100, 100, 99, 99), (99, 99, 98, 98)] + flat_rows(5, 98)
    res = sim(make_market(rows), SHORT, 100.0, 101.0, [(99.0, 0.5), (98.0, 0.5)])
    expected = (0.5 * 1 + 0.5 * 2 - fee((1, 100), (0.5, 99), (0.5, 98))) / 1.0
    assert res["net_r"] == pytest.approx(expected, abs=1e-9)


def test_stop_fills_at_stop_price_minus_fees():
    rows = flat_rows(3) + [(100, 100, 98.5, 98.6)] + flat_rows(3, 98.6)
    res = sim(make_market(rows), LONG, 100.0, 99.0, [(101.0, 1.0)])
    assert res["net_r"] == pytest.approx((-1.0 - fee((1, 100), (1, 99))) / 1.0, abs=1e-9)


def test_stop_checked_before_target_inside_one_minute():
    rows = flat_rows(2) + [(100, 101.5, 98.5, 100)] + flat_rows(3)  # touches stop AND target
    res = sim(make_market(rows), LONG, 100.0, 99.0, [(101.0, 1.0)])
    assert res["hits"] == 0 and res["net_r"] < -1.0


def test_gap_through_stop_fills_at_the_open():
    rows = flat_rows(2) + [(98.0, 98.2, 97.5, 98.0)] + flat_rows(2, 98.0)  # opens below the stop
    res = sim(make_market(rows), LONG, 100.0, 99.0, [(101.0, 1.0)])
    assert res["net_r"] == pytest.approx((-2.0 - fee((1, 100), (1, 98))) / 1.0, abs=1e-9)


def test_slippage_hits_entry_and_stop_but_not_targets():
    win = flat_rows(2) + [(100, 101.5, 100, 101.2)] + flat_rows(2, 101.2)
    lose = flat_rows(2) + [(100, 100, 98.5, 98.6)] + flat_rows(2, 98.6)
    slip = 10 / 10_000
    w0 = sim(make_market(win), LONG, 100.0, 99.0, [(101.0, 1.0)])["net_r"]
    w1 = sim(make_market(win), LONG, 100.0, 99.0, [(101.0, 1.0)], slip_bps=10)["net_r"]
    assert w0 - w1 == pytest.approx(100.0 * slip + 100.0 * slip * TAKER, abs=1e-9)  # entry only (+its fee)
    l0 = sim(make_market(lose), LONG, 100.0, 99.0, [(101.0, 1.0)])["net_r"]
    l1 = sim(make_market(lose), LONG, 100.0, 99.0, [(101.0, 1.0)], slip_bps=10)["net_r"]
    assert l0 - l1 > 100.0 * slip + 99.0 * slip * 0.9  # entry and stop both slip


def test_break_even_after_tp1_exits_at_entry_plus_round_trip_fee():
    rows = flat_rows(2) + [(100, 101, 100, 101)] + [(101, 101, 99.9, 100)] + flat_rows(3)
    ladder = [(101.0, 0.5), (103.0, 0.5)]
    be = sim(make_market(rows), LONG, 100.0, 99.0, ladder, stop_mode="be_after_tp1")
    none = sim(make_market(rows), LONG, 100.0, 99.0, ladder, stop_mode="none")
    be_level = 100.0 * (1 + 2 * TAKER)
    assert be["hits"] == 1 and be["fills"][-1][2] == pytest.approx(be_level)
    assert be["fills"][-1][3] is True  # the break-even stop closed the rest
    assert none["fills"][-1][3] is False  # without it the stop stays at 99 and is never touched


def test_minus_half_r_after_tp1_stops_at_half_r_below_entry():
    rows = flat_rows(2) + [(100, 101, 100, 101)] + [(101, 101, 99.2, 99.5)] + flat_rows(2, 99.5)
    ladder = [(101.0, 0.5), (103.0, 0.5)]
    res = sim(make_market(rows), LONG, 100.0, 99.0, ladder, stop_mode="minus_half_r_after_tp1")
    assert res["fills"][-1][2] == pytest.approx(99.5)  # entry - 0.5R
    expected = (0.5 * 1 + 0.5 * -0.5 - fee((1, 100), (0.5, 101), (0.5, 99.5))) / 1.0
    assert res["net_r"] == pytest.approx(expected, abs=1e-9)


def test_stop_move_applies_from_the_next_minute_only():
    # minute 3 hits TP1 and its low also dips to the new break-even level: must NOT stop out
    rows = flat_rows(2) + [(100, 101, 99.9, 100.5)] + [(100.5, 104, 100.4, 104)] + flat_rows(2, 104)
    res = sim(make_market(rows), LONG, 100.0, 99.0, [(101.0, 0.5), (103.0, 0.5)],
              stop_mode="be_after_tp1")
    assert res["hits"] == 2 and all(not f[3] for f in res["fills"])


def test_break_even_at_x_r_before_any_target():
    rows = flat_rows(2) + [(100, 101.1, 100, 101)] + [(101, 101, 99.9, 100)] + flat_rows(2)
    ladder = [(102.0, 1.0)]  # TP at 2R; +1R reached first, then price returns to entry
    res = sim(make_market(rows), LONG, 100.0, 99.0, ladder, stop_mode="be_at_r", x=1.0)
    assert res["hits"] == 0 and res["fills"][-1][2] == pytest.approx(100.0 * (1 + 2 * TAKER))
    plain = sim(make_market(rows), LONG, 100.0, 99.0, ladder, stop_mode="none")
    assert plain["fills"][-1][2] != pytest.approx(100.0 * (1 + 2 * TAKER))  # no stop hit, marked at end


def test_runner_trails_the_last_closed_candles():
    mk = make_market(flat_rows(700, 100.0))
    for i in range(700):  # price jumps to 103 then drifts: TP1 filled, runner left
        mk.M.o[i] = mk.M.h[i] = mk.M.l[i] = mk.M.c[i] = 100.0 if i < 5 else 103.0
    mk.M.h[5] = 103.0
    h = mk.bars["1h"]
    h["l"][:] = 102.0  # closed 1h candles trail at 102
    mk.M.l[600] = 101.5  # a later dip below the trail (>= 5 closed candles in) stops the runner
    mk.M.o[600] = 103.0
    res = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, [(101.0, 0.5)], stop_mode="none")
    assert res["hits"] == 1
    assert res["fills"][-1][3] is True and res["fills"][-1][2] == pytest.approx(102.0)


def test_funding_is_charged_on_the_open_fraction():
    rows = flat_rows(10) + [(100, 101, 100, 101)] + flat_rows(5, 101)
    funding = ([T0 + 5 * MIN], [0.001])  # long pays 0.1% of the notional
    res = sim(make_market(rows, funding=funding), LONG, 100.0, 99.0, [(101.0, 1.0)])
    assert res["fund_r"] == pytest.approx(-0.001 * 100.0 / 1.0, abs=1e-9)


def test_baseline_candidate_reproduces_the_trade_exactly():
    import schema
    rows = flat_rows(2) + [(100, 101, 100, 101)] + [(101, 103.5, 100.9, 103)] + flat_rows(3, 103)
    trade = {"sign": 1, "symbol": "BTCUSDT", "tf": "1h", "signal_ms": T0, "entry_ms": T0,
             "entry": 100.0, "stop": 99.0, "ladder": [[101.0, 0.5], [103.0, 0.5]], "be": True,
             "trail": 5, "family": "nested", "stage": "N2"}
    base = schema.normalize({"id": "b", "hypothesis": "baseline unchanged here"})
    mk = make_market(rows)
    got = replay.replay_trade(trade, base, mk, 3.0)
    ref = replay.simulate(mk, "1h", 1, T0, 100.0, 99.0, trade["ladder"], stop_mode="be_after_tp1", slip_bps=3.0)
    assert got["taken"] and got["r"] == pytest.approx(ref["r"])


def test_tp_fixed_r_and_leg_adaptation():
    import schema
    trade = {"sign": 1, "symbol": "BTCUSDT", "tf": "1h", "signal_ms": T0, "entry_ms": T0,
             "entry": 100.0, "stop": 99.0, "ladder": [[100.75, 0.15], [101.5, 0.5], [102.5, 0.2]],
             "be": False, "trail": 5, "family": "nested"}
    mk = make_market(flat_rows(5))
    c = schema.normalize({"id": "f", "hypothesis": "fixed R targets two legs", "tp": {"mode": "fixed_r", "r": [1.0, 2.0]}})
    lad = replay.candidate_ladder(trade, c, mk)
    assert [p for p, _ in lad] == [101.0, 102.0]
    assert [f for _, f in lad] == pytest.approx([0.15, 0.7])  # tail merged
    assert replay.adapt_fractions([0.5, 0.5], 3) == pytest.approx([0.5, 0.25, 0.25])


def test_mfe_is_the_best_move_in_favour_in_r():
    rows = flat_rows(2) + [(100, 100.5, 99.8, 100)] + [(100, 100, 98.5, 98.6)] + flat_rows(2, 98.6)
    long = sim(make_market(rows), LONG, 100.0, 99.0, [(101.0, 1.0)])
    assert long["mfe_r"] == pytest.approx(0.5)
    short = sim(make_market(flat_rows(2) + [(100, 100.2, 99.4, 100), (100, 101.5, 100, 101.4)] + flat_rows(2, 101.4)),
                SHORT, 100.0, 101.0, [(98.0, 1.0)])
    assert short["mfe_r"] == pytest.approx(0.6)
