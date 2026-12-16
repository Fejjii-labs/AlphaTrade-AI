"""PREREG_stop_after_tp1_2026-12-04.md: V1-V5 stop-after-TP1 rules (schema + replay maths)."""

from __future__ import annotations

import pytest
import replay
import schema

from conftest import MIN, T0, TF_MS, flat_bars, flat_rows, minute_grid

LONG, SHORT = 1, -1
M15 = 15 * MIN
B0 = T0 - 30 * M15  # 15m bar 30 opens at T0 (minutes 0-14), bar 31 at minute 15, ...
LADDER = [(101.0, 0.15), (102.0, 0.5), (103.0, 0.2)]  # runner 15%
BE = 100.0 * (1 + 2 * replay.TAKER)  # break-even plus round-trip fees, no slippage


def market(rows, closes: dict | None = None):
    bars = {tf: flat_bars(tf, 400 if tf != "4h" else 120, 100.0, B0) for tf in TF_MS}
    for k, c in (closes or {}).items():  # trigger-chart (15m) closes
        bars["15m"]["c"][k] = c
    return replay.Market(minute_grid(rows, T0), bars)


def sim(mk, mode="none", ladder=LADDER, sign=LONG, entry=100.0, stop=99.0, **kw):
    return replay.simulate(mk, "15m", sign, T0, entry, stop, ladder, stop_mode=mode, **kw)


def row(o, h, low, c):
    return (o, h, low, c)


def tp1_then(n_flat_before_drop, drop_minute=None, tp1_high=101.5, level=100.5, drop_low=98.0,
             n=400):
    """Minute 3 trades to ``tp1_high``; flat at ``level``; a drop to ``drop_low`` at ``drop_minute``."""
    rows = flat_rows(3) + [row(100.0, tp1_high, 100.0, level)] + flat_rows(n - 4, level)
    if drop_minute is not None:
        rows[drop_minute] = row(level, level, drop_low, drop_low)
    return rows


# ----------------------------------------------------------------------------- schema


def cand(**kw):
    return schema.normalize({"id": "x", "hypothesis": "stop after tp1 test", **kw})


def test_schema_new_modes_and_tp1_shift():
    for mode in ("be_on_close_beyond_tp1", "be_after_tp2", "tp2_time_exit"):
        c = cand(stop={"mode": mode})
        assert c["stop"] == {"mode": mode} and "tp1_shift" not in c
    c = cand(tp1_shift=0.15, stop={"mode": "minus_half_r_after_tp1"})
    assert c["tp1_shift"] == 0.15
    assert "tp1_shift" not in cand()  # only when used: earlier hashes unchanged
    for bad in ({"tp1_shift": 0.0}, {"tp1_shift": 0.6}, {"tp1_shift": "0.15"},
                {"tp1_shift": 0.15, "legs": [0.3, 0.35, 0.2]},
                {"tp1_shift": 0.15, "tp": {"mode": "fixed_r", "r": [1, 2, 3]}},
                {"stop": {"mode": "tp2_time_exit", "x": 1}}):
        with pytest.raises(schema.CandidateError):
            cand(**bad)


# ----------------------------------------------------------------------------- V1 (existing mode)


def test_v1_minus_half_after_tp1_caps_the_loss():
    mk = market(tp1_then(0, drop_minute=40))
    base, v1 = sim(mk, "none"), sim(mk, "minus_half_r_after_tp1")
    assert base["fills"][-1][2] == 99.0 and v1["fills"][-1][2] == 99.5
    assert v1["r"] > base["r"] and v1["hits"] == base["hits"] == 1


# ----------------------------------------------------------------------------- V3


def test_v3_be_after_tp2_only():
    rows = tp1_then(0, drop_minute=40, tp1_high=102.2)  # TP1 and TP2 fill at minute 3
    mk = market(rows)
    base, v3 = sim(mk, "none"), sim(mk, "be_after_tp2")
    assert v3["hits"] == 2 and v3["fills"][-1][2] == pytest.approx(BE)
    assert base["fills"][-1][2] == 99.0 and v3["r"] > base["r"]
    mk = market(tp1_then(0, drop_minute=40))  # only TP1: nothing changes
    assert sim(mk, "be_after_tp2")["r"] == pytest.approx(sim(mk, "none")["r"])


# ----------------------------------------------------------------------------- V2


def test_v2_no_move_when_no_candle_closes_beyond_tp1():
    mk = market(tp1_then(0, drop_minute=40))  # every 15m close stays 100
    assert sim(mk, "be_on_close_beyond_tp1")["r"] == pytest.approx(sim(mk, "none")["r"])


def test_v2_moves_from_the_minute_after_the_close_beyond_tp1():
    mk = market(tp1_then(0, drop_minute=40), closes={30: 101.2})  # the TP1 candle closes beyond
    v2 = sim(mk, "be_on_close_beyond_tp1")
    assert v2["fills"][-1][2] == pytest.approx(BE) and v2["final_stop"] == pytest.approx(BE)
    # a drop inside the TP1 candle, before its close, still hits the original stop (no look-ahead)
    mk = market(tp1_then(0, drop_minute=10), closes={30: 101.2})
    assert sim(mk, "be_on_close_beyond_tp1")["fills"][-1][2] == 99.0
    # a later candle closing beyond also counts; the drop before that close does not move it
    mk = market(tp1_then(0, drop_minute=20), closes={31: 101.2})
    assert sim(mk, "be_on_close_beyond_tp1")["fills"][-1][2] == 99.0
    mk = market(tp1_then(0, drop_minute=31), closes={31: 101.2})
    assert sim(mk, "be_on_close_beyond_tp1")["fills"][-1][2] == pytest.approx(BE)


def test_v2_short_side():
    rows = flat_rows(3) + [row(100.0, 100.0, 98.5, 99.5)] + flat_rows(396, 99.5)
    rows[40] = row(99.5, 102.0, 99.5, 102.0)
    ladder = [(99.0, 0.15), (98.0, 0.5), (97.0, 0.2)]
    mk = market(rows, closes={30: 98.8})
    v2 = sim(mk, "be_on_close_beyond_tp1", ladder=ladder, sign=SHORT, stop=101.0)
    assert v2["fills"][-1][2] == pytest.approx(100.0 * (1 - 2 * replay.TAKER))
    mk = market(rows, closes={30: 99.2})  # closes back above TP1: not beyond
    assert sim(mk, "be_on_close_beyond_tp1", ladder=ladder, sign=SHORT, stop=101.0)[
        "fills"][-1][2] == 101.0


# ----------------------------------------------------------------------------- V5


def test_v5_closes_at_the_open_after_12_closed_candles_without_tp2():
    mk = market(tp1_then(0))  # TP1 in candle 30; candles 31..42 close; exit at candle 43's open
    v5 = sim(mk, "none", tp2_exit=True)
    assert v5["timed_out"] and v5["hits"] == 1
    t, frac, price, is_stop = v5["fills"][-1]
    assert t == T0 + 13 * 15 * MIN and price == 100.5 and is_stop and frac == pytest.approx(0.85)
    assert not sim(mk, "none")["timed_out"]


def test_v5_tp2_in_time_ends_the_rule_and_late_tp2_is_cut():
    rows = tp1_then(0)
    rows[150] = row(100.5, 102.2, 100.5, 100.5)  # TP2 before minute 195
    mk = market(rows)
    assert sim(mk, "none", tp2_exit=True)["r"] == pytest.approx(sim(mk, "none")["r"])
    rows = tp1_then(0)
    rows[200] = row(100.5, 102.2, 100.5, 100.5)  # TP2 after the time exit
    v5 = sim(market(rows), "none", tp2_exit=True)
    assert v5["timed_out"] and v5["hits"] == 1


def test_v5_keeps_the_family_stop_rule():
    mk = market(tp1_then(0, drop_minute=40))
    a = sim(mk, "be_after_tp1", tp2_exit=True)
    assert a["fills"][-1][2] == pytest.approx(BE) and not a["timed_out"]


# ----------------------------------------------------------------------------- V4


def test_shift_tp1():
    assert replay.shift_tp1(LADDER, 0.15) == [(101.0, 0.3), (102.0, 0.35), (103.0, 0.2)]
    assert replay.shift_tp1([(101.0, 0.15), (102.0, 0.7)], 0.15) == [(101.0, 0.3), (102.0, 0.55)]
    assert replay.shift_tp1([(101.0, 0.15), (102.0, 0.1)], 0.15) == [(101.0, 0.15), (102.0, 0.1)]
    assert replay.shift_tp1([(101.0, 0.85)], 0.15) == [(101.0, 0.85)]


def test_replay_trade_v4_ladder_and_stop():
    trade = {"id": "t", "family": "nested", "symbol": "BTCUSDT", "tf": "15m", "sign": LONG,
             "signal_ms": T0, "entry_ms": T0, "entry": 100.0, "stop": 99.0,
             "ladder": [list(x) for x in LADDER], "be": False, "trail": 5}
    mk = market(tp1_then(0, drop_minute=40))
    c = schema.normalize({"id": "v4", "hypothesis": "stop after tp1 test", "tp1_shift": 0.15,
                          "stop": {"mode": "minus_half_r_after_tp1"}, "enforce_live_checks": False})
    res = replay.replay_trade(trade, c, mk, 0.0)
    assert res["taken"] and res["ladder"] == [(101.0, 0.3), (102.0, 0.35), (103.0, 0.2)]
    assert res["fills"][0][1] == 0.3 and res["fills"][-1][2] == 99.5
    v1 = replay.replay_trade(trade, cand(stop={"mode": "minus_half_r_after_tp1"}), mk, 0.0)
    assert res["r"] > v1["r"]  # more banked at TP1, same -0.5R exit


def test_replay_trade_v5_uses_the_family_baseline_stop():
    trade = {"id": "t", "family": "dline", "symbol": "BTCUSDT", "tf": "15m", "sign": LONG,
             "signal_ms": T0, "entry_ms": T0, "entry": 100.0, "stop": 99.0,
             "ladder": [list(x) for x in LADDER], "be": True, "trail": 5}
    mk = market(tp1_then(0, drop_minute=40))
    res = replay.replay_trade(trade, cand(stop={"mode": "tp2_time_exit"}), mk, 0.0)
    assert res["fills"][-1][2] == pytest.approx(BE)  # D-line keeps break-even after TP1
    trade["be"] = False
    res = replay.replay_trade(trade, cand(stop={"mode": "tp2_time_exit"}), market(tp1_then(0)), 0.0)
    assert res["fills"][-1][0] == T0 + 13 * 15 * MIN
