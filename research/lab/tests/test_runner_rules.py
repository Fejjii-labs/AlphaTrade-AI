"""stop.mode = runner (PREREG_runner_rules.md): schema, swing trail, early trail, give-back lock."""

from __future__ import annotations

import csv
import glob
import os

import numpy as np
import pytest
import replay
import schema

from conftest import HOUR, LAB, MIN, T0, TF_MS, flat_bars, flat_rows, minute_grid

LONG, SHORT = 1, -1
B0 = T0 - 30 * HOUR  # 1h bars start 30 hours before the entry (bar 30 opens at T0)


def hour_bars(lows=None, highs=None, n: int = 80):
    """1h bars 99.5-100.5 from B0; ``lows`` / ``highs`` set a bar's low / high (the other side
    moves 1.0 away so that every bar stays consistent)."""
    b = flat_bars("1h", n, 100.0, B0)
    b["h"][:], b["l"][:] = 100.5, 99.5
    for i, low in (lows or {}).items():
        b["l"][i], b["h"][i] = low, low + 1.0
        b["o"][i] = b["c"][i] = low + 0.5
    for i, high in (highs or {}).items():
        b["h"][i], b["l"][i] = high, high - 1.0
        b["o"][i] = b["c"][i] = high - 0.5
    return b


def market(h1=None, rows=None):
    bars = {tf: flat_bars(tf, 400 if tf != "4h" else 120, 100.0, B0) for tf in TF_MS}
    bars["1h"] = h1 if h1 is not None else hour_bars()
    return replay.Market(minute_grid(rows or flat_rows(10), T0), bars)


def runner(**stop):
    return schema.normalize({"id": "r", "hypothesis": "runner rule test case",
                             "stop": {"mode": "runner", **stop}})


SWING_LOWS = {31: 101.5, 32: 101.4, 33: 101.0, 34: 101.3, 35: 101.6}  # swing low at bar 33


# ----------------------------------------------------------------------------- schema


def test_schema_defaults_and_validation():
    assert runner()["stop"] == {"mode": "runner", "be_after_tp1": False, "trail": "candles",
                                "trail_tf": "trade", "trail_from": "last", "lock": False,
                                "families": ["dline", "live", "nested"]}
    for bad in ({"trail": "chandelier"}, {"trail": "swing", "trail_tf": "1h"},
                {"trail": "swing", "trail_from": "tp1"}, {"lock": 1}, {"be_after_tp1": "yes"},
                {"trail_tf": "x4"}, {"trail_from": "tp2"}, {"families": []}, {"level": "swing"},
                {"from_tp": 2}, {"keep": 0.6}):
        with pytest.raises(schema.CandidateError):
            runner(**bad)
    for mode, key in (("none", {"lock": True}), ("structure", {"level": "swing", "lock": True}),
                      ("be_after_tp1", {"trail": "swing"})):
        with pytest.raises(schema.CandidateError):
            schema.normalize({"id": "r", "hypothesis": "runner rule test case",
                              "stop": {"mode": mode, **key}})


def test_every_logged_candidate_hash_unchanged():
    with open(os.path.join(LAB, "leaderboard.csv"), newline="") as handle:
        logged = {r["candidate_id"]: r["candidate_hash"] for r in csv.DictReader(handle)}
    checked = 0
    for path in glob.glob(os.path.join(LAB, "candidates", "*.json")):
        c = schema.load_candidate(path)
        if c["id"] in logged and c["stop"]["mode"] != "runner":
            assert schema.candidate_hash(c) == logged[c["id"]], c["id"]
            checked += 1
    assert checked >= 11  # the six first candidates and the five structure stops


def test_prereg_candidates_load():
    want = {"runner-swing-x4": (False, "swing", "x4", "last", False),
            "runner-swing-from-tp2": (False, "swing", "trade", "tp2", False),
            "runner-giveback-lock": (False, "candles", "trade", "last", True)}
    for cid, spec in want.items():
        for suffix, be in (("", False), ("-be", True)):
            path = os.path.join(LAB, "candidates", f"{cid}{suffix}.json")
            if not os.path.exists(path):
                continue
            s = schema.load_candidate(path)["stop"]
            got = (s["be_after_tp1"], s["trail"], s["trail_tf"], s["trail_from"], s["lock"])
            assert got == (be, *spec[1:]) and s["families"] == ["nested"], path


# ----------------------------------------------------------------------------- swing trail


def test_trail_swing_needs_confirmation_and_allows_pre_entry_swings():
    mk = market(hour_bars(SWING_LOWS))
    # bar 35 closes at T0 + 6h: before that the bar-33 low is not confirmed (equal lows elsewhere
    # are not pivots, so there is no swing at all)
    assert replay.trail_swing_stop(mk, "1h", LONG, T0 + 6 * HOUR - MIN, 103.0) is None
    a = mk.atr("1h")[35]
    assert replay.trail_swing_stop(mk, "1h", LONG, T0 + 6 * HOUR, 103.0) == pytest.approx(101.0 - 0.1 * a)
    # a pre-entry swing (bar 20) counts for a trail
    mk2 = market(hour_bars({18: 99.0, 19: 98.8, 20: 98.0, 21: 98.9, 22: 99.1}))
    a2 = mk2.atr("1h")[29]
    assert replay.trail_swing_stop(mk2, "1h", LONG, T0, 100.0) == pytest.approx(98.0 - 0.1 * a2)


def test_trail_swing_skips_levels_above_price_to_older_swing():
    lows = {18: 99.0, 19: 98.8, 20: 98.0, 21: 98.9, 22: 99.1, **SWING_LOWS}
    mk = market(hour_bars(lows))
    a = mk.atr("1h")[35]
    got = replay.trail_swing_stop(mk, "1h", LONG, T0 + 6 * HOUR, 100.5)  # bar-33 stop above price
    assert got == pytest.approx(98.0 - 0.1 * a)


def test_trail_swing_short_mirror_and_no_lookahead():
    mk = market(hour_bars(highs={31: 98.5, 32: 98.6, 33: 99.0, 34: 98.7, 35: 98.4}))
    ms = T0 + 6 * HOUR + 20 * MIN
    got = replay.trail_swing_stop(mk, "1h", SHORT, ms, 97.0)
    assert got == pytest.approx(99.0 + 0.1 * mk.atr("1h")[35])
    k = replay.closed_idx(mk.bars["1h"], "1h", ms)
    for key in ("o", "h", "l", "c"):
        mk.bars["1h"][key][k + 1 :] = np.where(key == "h", 1e9, -1e9)
    mk._atr.clear()
    assert replay.trail_swing_stop(mk, "1h", SHORT, ms, 97.0) == got


# ----------------------------------------------------------------------------- engine


def drop_after_tp2_rows():
    # minute 370 (after bar 35 closed at minute 360): TP1 101 and TP2 102 fill; minute 371 drops
    return flat_rows(370, 100.5) + [(100.5, 102.2, 100.5, 102.1), (102.1, 102.1, 100.6, 100.6)] \
        + flat_rows(5, 100.6)


def test_default_runner_is_the_baseline_and_be_matches_be_after_tp1():
    mk = market(hour_bars(SWING_LOWS), drop_after_tp2_rows())
    ladder = [(101.0, 0.15), (102.0, 0.5), (105.0, 0.2)]
    for be, mode in ((False, "none"), (True, "be_after_tp1")):
        got = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="runner",
                              runner=runner(be_after_tp1=be)["stop"], slip_bps=3)
        assert got == replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode=mode,
                                      slip_bps=3)


def test_trail_from_tp2_moves_the_stop_while_tp3_is_open():
    mk = market(hour_bars(SWING_LOWS), drop_after_tp2_rows())
    ladder = [(101.0, 0.15), (102.0, 0.5), (105.0, 0.2)]
    r2 = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="runner",
                         runner=runner(trail="swing", trail_from="tp2")["stop"])
    base = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="none")
    level = 101.0 - 0.1 * mk.atr("1h")[35]
    assert r2["hits"] == 2 and r2["fills"][-1][3] and r2["fills"][-1][2] == pytest.approx(level)
    assert r2["fills"][-1][1] == pytest.approx(0.35)  # the TP3 leg and the runner
    assert base["hits"] == 2 and not base["fills"][-1][3]  # baseline still open at the end
    # with trail_from = last the stop does not move before TP3
    r1 = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="runner",
                         runner=runner(trail="swing")["stop"])
    assert r1 == base


def test_swing_trail_on_the_chart_4x_up_after_the_last_target():
    mk = market(hour_bars(SWING_LOWS), drop_after_tp2_rows())  # 15m bars flat at 100
    ladder = [(101.0, 0.35), (102.0, 0.5)]
    r1 = replay.simulate(mk, "15m", LONG, T0, 100.0, 99.0, ladder, stop_mode="runner",
                         runner=runner(trail="swing", trail_tf="x4")["stop"])
    base = replay.simulate(mk, "15m", LONG, T0, 100.0, 99.0, ladder, stop_mode="none")
    level = 101.0 - 0.1 * mk.atr("1h")[35]
    assert r1["fills"][-1][2] == pytest.approx(level) and r1["fills"][-1][1] == pytest.approx(0.15)
    assert not base["fills"][-1][3]  # 5-candle trail at 100 on flat 15m bars: still open
    assert r1["r"] > base["r"]


FAR = [(110.0, 0.5), (120.0, 0.5)]


def test_giveback_lock_keeps_half_from_two_r():
    rows = flat_rows(3) + [(100, 103, 100, 102.9), (102.9, 102.9, 101.0, 101.0)] + flat_rows(3, 101)
    mk = market(rows=rows)
    got = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, FAR, stop_mode="runner",
                          runner=runner(lock=True)["stop"])
    assert got["fills"][-1][3] and got["fills"][-1][2] == pytest.approx(101.5)  # 100 + 0.5 * 3R
    base = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, FAR, stop_mode="none")
    assert not base["fills"][-1][3]


def test_giveback_lock_not_before_two_r_and_from_next_minute():
    rows = flat_rows(3) + [(100, 101.9, 100, 101.8), (101.8, 101.8, 100.2, 100.2)] + flat_rows(3, 100.2)
    got = replay.simulate(market(rows=rows), "1h", LONG, T0, 100.0, 99.0, FAR, stop_mode="runner",
                          runner=runner(lock=True)["stop"])
    assert not got["fills"][-1][3]  # best 1.9R: no lock
    # +3R and back to 99.5 in the same minute: the lock is not active yet; next minute gaps under it
    rows = flat_rows(3) + [(100, 103, 99.5, 99.6)] + flat_rows(3, 99.6)
    got = replay.simulate(market(rows=rows), "1h", LONG, T0, 100.0, 99.0, FAR, stop_mode="runner",
                          runner=runner(lock=True)["stop"])
    assert got["fills"][-1][0] == T0 + 5 * MIN and got["fills"][-1][2] == pytest.approx(99.6)


def test_giveback_lock_short_mirror_and_tighter_rule_wins():
    rows = flat_rows(3) + [(100, 100, 97, 97.1), (97.1, 99, 97.1, 99)] + flat_rows(3, 99)
    got = replay.simulate(market(rows=rows), "1h", SHORT, T0, 100.0, 101.0, [(90.0, 0.5), (80.0, 0.5)],
                          stop_mode="runner",
                          runner=runner(lock=True)["stop"])
    assert got["fills"][-1][2] == pytest.approx(98.5)
    # break-even after TP1 is tighter than a lock that is not yet active
    rows = flat_rows(3) + [(100, 101.2, 100, 101.1), (101.1, 101.1, 99.5, 99.5)] + flat_rows(3, 99.5)
    got = replay.simulate(market(rows=rows), "1h", LONG, T0, 100.0, 99.0, [(101.0, 0.5), (110.0, 0.5)],
                          stop_mode="runner", runner=runner(lock=True, be_after_tp1=True)["stop"])
    assert got["fills"][-1][3] and got["fills"][-1][2] > 100.0


def test_families_outside_scope_replay_the_baseline():
    mk = market(hour_bars(SWING_LOWS), drop_after_tp2_rows())
    trade = {"family": "dline", "symbol": "BTCUSDT", "tf": "1h", "sign": LONG, "signal_ms": T0,
             "entry_ms": T0, "entry": 100.0, "stop": 99.0,
             "ladder": [[101.0, 0.15], [102.0, 0.5], [105.0, 0.2]], "be": False, "trail": 5,
             "stage": None}
    c = runner(trail="swing", trail_from="tp2", families=["nested"])
    base = schema.normalize({"id": "b", "hypothesis": "baseline unchanged here"})
    assert replay.replay_trade(trade, c, mk, 3) == replay.replay_trade(trade, base, mk, 3)
    nested = dict(trade, family="nested")
    assert replay.replay_trade(nested, c, mk, 3)["r"] > replay.replay_trade(nested, base, mk, 3)["r"]
