"""stop.mode = structure (PREREG_structure_stops.md): schema, levels, no look-ahead, engine."""

from __future__ import annotations

import csv
import glob
import json
import os

import numpy as np
import pytest
import replay
import schema

from conftest import HOUR, LAB, MIN, T0, TF_MS, flat_bars, flat_rows, minute_grid

LONG, SHORT = 1, -1
B0 = T0 - 30 * HOUR  # 1h bars start 30 hours before the entry (bar 30 opens at T0)


def hour_bars(lows: dict[int, float] | None = None, prices: dict[int, float] | None = None,
              spans: dict[int, float] | None = None, n: int = 80):
    """1h bars at 100 (+/-0.5) from B0; ``prices`` sets a bar's mid, ``lows`` its low,
    ``spans`` its half range."""
    b = flat_bars("1h", n, 100.0, B0)
    for i in range(n):
        mid = (prices or {}).get(i, 100.0)
        half = (spans or {}).get(i, 0.5)
        b["o"][i] = b["c"][i] = mid
        b["h"][i], b["l"][i] = mid + half, mid - half
    for i, low in (lows or {}).items():
        b["l"][i] = low
    return b


def market(h1: dict, rows=None):
    bars = {tf: flat_bars(tf, 400 if tf != "4h" else 120, 100.0, B0) for tf in TF_MS}
    bars["1h"] = h1
    return replay.Market(minute_grid(rows or flat_rows(10), T0), bars)


def cand(**stop):
    return schema.normalize({"id": "s", "hypothesis": "structure stop test case",
                             "stop": {"mode": "structure", **stop}})


# ----------------------------------------------------------------------------- schema


def test_schema_defaults_and_validation():
    c = cand(level="swing")
    assert c["stop"] == {"mode": "structure", "level": "swing", "tf": "trade", "be_after_tp1": True,
                         "from_tp": 1, "families": ["dline", "live", "nested"]}
    for bad in ({"level": "pivot"}, {"level": "swing", "tf": "1h"}, {"level": "swing", "from_tp": 0},
                {"level": "swing", "be_after_tp1": 1}, {"level": "swing", "families": ["x"]},
                {"level": "swing", "buffer": 0.2}):
        with pytest.raises(schema.CandidateError):
            cand(**bad)
    with pytest.raises(schema.CandidateError):  # structure keys only with mode = structure
        schema.normalize({"id": "s", "hypothesis": "structure stop test case",
                          "stop": {"mode": "none", "level": "swing"}})


def test_existing_candidate_hashes_unchanged():
    with open(os.path.join(LAB, "leaderboard.csv"), newline="") as handle:
        logged = {r["candidate_id"]: r["candidate_hash"] for r in csv.DictReader(handle)}
    checked = 0
    for path in glob.glob(os.path.join(LAB, "candidates", "*.json")):
        c = schema.load_candidate(path)
        if c["id"] in logged and c["stop"]["mode"] != "structure":
            assert schema.candidate_hash(c) == logged[c["id"]], c["id"]
            checked += 1
    assert checked >= 6


def test_prereg_candidates_load():
    ids = {"stop-struct-swing-trade", "stop-struct-swing-htf", "stop-struct-step-lock",
           "stop-struct-range", "stop-struct-no-be-swing-from-tp2"}
    for cid in ids:
        path = os.path.join(LAB, "candidates", f"{cid}.json")
        if os.path.exists(path):
            c = schema.load_candidate(path)
            assert c["stop"]["mode"] == "structure" and c["stop"]["families"] == ["nested"]


# ----------------------------------------------------------------------------- levels


def swing_market():
    # pre-entry swing low ABOVE the entry at bar 27 (must be ignored: not formed during the trade)
    lows = {25: 100.4, 26: 100.4, 27: 100.2, 28: 100.4, 29: 100.4}
    prices = dict.fromkeys(range(31, 80), 102.0)
    lows.update({31: 101.5, 32: 101.4, 33: 101.0, 34: 101.3, 35: 101.6})  # swing low at bar 33
    return market(hour_bars(lows, prices))


def test_swing_needs_two_closed_candles_after_it_and_ignores_pre_entry_swings():
    mk = swing_market()
    # bar 35 closes at T0 + 6h: before that the bar-33 low is not confirmed
    assert replay.swing_stop(mk, "1h", LONG, 100.0, T0, T0 + 6 * HOUR - MIN, 103.0) is None
    got = replay.swing_stop(mk, "1h", LONG, 100.0, T0, T0 + 6 * HOUR, 103.0)
    a = mk.atr("1h")[35]
    assert got == pytest.approx(101.0 - 0.1 * a)


def test_swing_must_be_beyond_entry_and_below_price():
    mk = swing_market()
    assert replay.swing_stop(mk, "1h", LONG, 101.2, T0, T0 + 6 * HOUR, 103.0) is None  # not beyond
    assert replay.swing_stop(mk, "1h", LONG, 100.0, T0, T0 + 6 * HOUR, 100.85) is None  # above price


def test_swing_no_lookahead_garbage_in_open_candles():
    mk = swing_market()
    ms = T0 + 6 * HOUR + 20 * MIN
    before = replay.swing_stop(mk, "1h", LONG, 100.0, T0, ms, 103.0)
    k = replay.closed_idx(mk.bars["1h"], "1h", ms)
    for key in ("o", "h", "l", "c"):
        mk.bars["1h"][key][k + 1 :] = np.where(key == "h", 1e9, -1e9)
    mk._atr.clear()
    assert replay.swing_stop(mk, "1h", LONG, 100.0, T0, ms, 103.0) == before


def test_short_swing_is_the_mirror():
    b = hour_bars(prices=dict.fromkeys(range(31, 80), 98.0))
    for i, hi in {31: 98.5, 32: 98.6, 33: 99.0, 34: 98.7, 35: 98.4}.items():
        b["h"][i] = hi
    mk = market(b)
    got = replay.swing_stop(mk, "1h", SHORT, 100.0, T0, T0 + 6 * HOUR, 97.0)
    assert got == pytest.approx(99.0 + 0.1 * mk.atr("1h")[35])


def test_range_edge_and_fallback_to_swing():
    prices = {31: 101.0, 32: 102.0, 33: 103.0, 34: 104.0}
    prices.update(dict.fromkeys(range(35, 41), 104.6))
    spans = dict.fromkeys(range(35, 41), 0.2)
    mk = market(hour_bars(prices=prices, spans=spans))
    ms = T0 + 11 * HOUR  # bar 40 closed
    a = mk.atr("1h")[40]
    assert 1.3 < 1.5 * a <= 2.3  # extends back to bar 34 (low 103.5), not bar 33
    got = replay.range_stop(mk, "1h", LONG, 100.0, T0, ms, 105.0)
    assert got == pytest.approx(103.5 - 0.1 * a)
    # every post-entry window too wide: no range; structure_level falls back to the swing
    wide = dict.fromkeys(range(30, 80), 3.0)
    mk2 = market(hour_bars(lows={33: 98.0}, prices={i: 101.0 + i for i in range(30, 80)}, spans=wide))
    assert replay.range_stop(mk2, "1h", LONG, 100.0, T0, ms, 200.0) is None
    cfg = cand(level="range")["stop"]
    assert replay.structure_level(mk2, "1h", cfg, LONG, 100.0, T0, ms, 200.0, 1, [1, 2]) == \
        replay.swing_stop(mk2, "1h", LONG, 100.0, T0, ms, 200.0)


# ----------------------------------------------------------------------------- engine


def test_simulate_moves_stop_to_swing_after_tp1():
    rows = flat_rows(370, 100.5) + [(100.5, 101.8, 100.5, 101.7), (101.7, 101.7, 100.5, 100.6)] \
        + flat_rows(5, 100.6)
    h1 = swing_market().bars["1h"]
    ladder = [(100.8, 0.5), (103.0, 0.5)]
    mk = market(h1, rows)
    s = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="structure",
                        structure=cand(level="swing")["stop"])
    be = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="be_after_tp1")
    level = 101.0 - 0.1 * mk.atr("1h")[35]
    assert s["hits"] == 1 and s["fills"][-1][2] == pytest.approx(level) and s["fills"][-1][3]
    assert s["r"] > be["r"]


def test_no_be_until_from_tp():
    rows = flat_rows(370, 100.5) + [(100.5, 101.8, 100.5, 101.7), (101.7, 101.7, 98.0, 98.5)] \
        + flat_rows(5, 98.5)
    mk = market(swing_market().bars["1h"], rows)
    s5 = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, [(100.8, 0.5), (103.0, 0.5)],
                         stop_mode="structure",
                         structure=cand(level="swing", be_after_tp1=False, from_tp=2)["stop"])
    assert s5["fills"][-1][2] == pytest.approx(99.0)  # the initial stop, no move after TP1


def test_step_lock_after_tp2_goes_to_tp1_price():
    rows = flat_rows(3) + [(100, 101.2, 100, 101.1), (101.1, 102.2, 101.1, 102.1),
                           (102.1, 102.1, 100.5, 100.6)] + flat_rows(3, 100.6)
    mk = market(hour_bars(), rows)
    ladder = [(101.0, 0.3), (102.0, 0.3), (103.0, 0.3)]
    s = replay.simulate(mk, "1h", LONG, T0, 100.0, 99.0, ladder, stop_mode="structure",
                        structure=cand(level="step")["stop"])
    assert s["hits"] == 2 and s["fills"][-1][2] == pytest.approx(101.0) and s["fills"][-1][3]


def test_families_outside_scope_replay_the_baseline():
    mk = market(swing_market().bars["1h"],
                flat_rows(370, 100.5) + [(100.5, 101.8, 100.5, 101.7), (101.7, 101.7, 100.5, 100.6)]
                + flat_rows(5, 100.6))
    trade = {"family": "dline", "symbol": "BTCUSDT", "tf": "1h", "sign": LONG, "signal_ms": T0,
             "entry_ms": T0, "entry": 100.0, "stop": 99.0, "ladder": [[100.8, 0.5], [103.0, 0.5]],
             "be": True, "trail": 5, "stage": None}
    only_nested = cand(level="swing", families=["nested"])
    base = schema.normalize({"id": "b", "hypothesis": "baseline unchanged here"})
    assert replay.replay_trade(trade, only_nested, mk, 3) == replay.replay_trade(trade, base, mk, 3)
    nested = dict(trade, family="nested")
    assert replay.replay_trade(nested, only_nested, mk, 3)["r"] != \
        replay.replay_trade(nested, base, mk, 3)["r"]


def test_candidate_files_are_json():
    for path in glob.glob(os.path.join(LAB, "candidates", "stop-struct-*.json")):
        with open(path) as handle:
            json.load(handle)
