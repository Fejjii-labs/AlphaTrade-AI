"""PREREG_exit_ideas_2026-12-03.md: runner fractions, ATR trail, extension half-exit, time stop."""

from __future__ import annotations

import csv
import glob
import os

import numpy as np
import pytest
import replay
import schema

from conftest import LAB, MIN, T0, TF_MS, flat_bars, flat_rows, minute_grid

LONG, SHORT = 1, -1
M15 = 15 * MIN
B0 = T0 - 30 * M15  # 15m bar 30 opens at T0


def market(rows, ext=None):
    bars = {tf: flat_bars(tf, 400 if tf != "4h" else 120, 100.0, B0) for tf in TF_MS}
    b = bars["15m"]
    b["h"][:], b["l"][:] = 100.5, 99.5  # true range 1.0 -> ATR(14) = 1.0
    return replay.Market(minute_grid(rows, T0), bars, ext=ext)


def runner(**stop):
    return schema.normalize({"id": "x", "hypothesis": "exit idea test case",
                             "stop": {"mode": "runner", "families": ["nested"], **stop}})


LADDER = [(101.0, 0.5), (102.0, 0.35)]  # runner 15%


def spike_rows(n=400, after=103.0):
    """Minute 3 trades up to 103.5 (both targets fill), then flat at ``after``."""
    return flat_rows(3) + [(100.0, 103.5, 100.0, after)] + flat_rows(n - 4, after)


def sim(mk, stop, sign=LONG, entry=100.0, s=99.0, ladder=LADDER, **kw):
    return replay.simulate(mk, "15m", sign, T0, entry, s, ladder, stop_mode="runner",
                           runner=runner(**stop)["stop"], **kw)


# ----------------------------------------------------------------------------- schema


def test_schema_new_keys_only_when_used_and_validated():
    plain = runner()["stop"]
    assert set(plain) == {"mode", "be_after_tp1", "trail", "trail_tf", "trail_from", "lock", "families"}
    full = runner(trail="atr", fractions=[0.15, 0.35, 0.2], ext_half=True, time_stop=True)["stop"]
    assert full["trail"] == "atr" and full["fractions"] == [0.15, 0.35, 0.2]
    assert full["ext_half"] is True and full["time_stop"] is True
    for bad in ({"trail": "atr", "trail_tf": "x4"}, {"trail": "atr", "trail_from": "tp2"},
                {"fractions": [0.5, 0.6]}, {"fractions": []}, {"fractions": [0.1] * 4},
                {"ext_half": "yes"}, {"time_stop": 12}):
        with pytest.raises(schema.CandidateError):
            runner(**bad)
    with pytest.raises(schema.CandidateError):
        schema.normalize({"id": "x", "hypothesis": "exit idea test case",
                          "stop": {"mode": "baseline", "time_stop": True}})


def test_every_logged_candidate_hash_unchanged_including_runner_rules():
    with open(os.path.join(LAB, "leaderboard.csv"), newline="") as handle:
        logged = {r["candidate_id"]: r["candidate_hash"] for r in csv.DictReader(handle)}
    checked = 0
    for path in glob.glob(os.path.join(LAB, "candidates", "*.json")):
        c = schema.load_candidate(path)
        if c["id"] in logged:
            assert schema.candidate_hash(c) == logged[c["id"]], c["id"]
            checked += 1
    assert checked >= 17


def test_prereg_candidates_load():
    want = {"runner-legs-bigger": {"fractions": [0.15, 0.35, 0.2]}, "runner-atr-trail": {"trail": "atr"},
            "runner-ext-half": {"ext_half": True}, "runner-time-stop": {"time_stop": True}}
    for cid, keys in want.items():
        path = os.path.join(LAB, "candidates", f"{cid}.json")
        if not os.path.exists(path):
            continue
        s = schema.load_candidate(path)["stop"]
        assert s["families"] == ["nested"] and s["be_after_tp1"] is False and not s["lock"], path
        for k, v in keys.items():
            assert s[k] == v, path
        extra = {"fractions", "ext_half", "time_stop"} & set(s)
        assert extra <= set(keys), path  # one change per candidate
        assert s["trail"] == keys.get("trail", "candles"), path


def test_defaults_replay_the_baseline():
    mk = market(spike_rows(after=100.4))
    assert sim(mk, {}, slip_bps=3) == replay.simulate(mk, "15m", LONG, T0, 100.0, 99.0, LADDER,
                                                       stop_mode="none", slip_bps=3)


# ----------------------------------------------------------------------------- fractions (A)


def nested_trade(ladder, family="nested", tid="t1"):
    return {"id": tid, "family": family, "symbol": "BTCUSDT", "tf": "15m", "sign": LONG,
            "signal_ms": T0, "entry_ms": T0, "entry": 100.0, "stop": 99.0,
            "ladder": [list(x) for x in ladder], "be": False, "trail": 5, "stage": "N2"}


def test_fractions_bigger_runner_and_two_target_merge():
    rows = flat_rows(3) + [(100.0, 106.0, 100.0, 105.0)] + flat_rows(10, 105.0)  # all targets fill
    mk = market(rows)
    c = schema.normalize({"id": "x", "hypothesis": "exit idea test case",
                          "stop": {"mode": "runner", "families": ["nested"],
                                   "fractions": [0.15, 0.35, 0.2]},
                          "enforce_live_checks": False})
    three = [(101.0, 0.15), (102.0, 0.5), (103.0, 0.2)]
    got = replay.simulate(mk, "15m", LONG, T0, 100.0, 99.0, [(101.0, 0.15), (102.0, 0.35), (103.0, 0.2)],
                          stop_mode="none")
    assert replay.replay_trade(nested_trade(three), c, mk, 0)["r"] == pytest.approx(got["r"])
    assert [f[1] for f in got["fills"]] == pytest.approx([0.15, 0.35, 0.2, 0.3])
    two = [(101.0, 0.15), (102.0, 0.7)]
    got2 = replay.simulate(mk, "15m", LONG, T0, 100.0, 99.0, [(101.0, 0.15), (102.0, 0.55)],
                           stop_mode="none")
    assert replay.replay_trade(nested_trade(two), c, mk, 0)["r"] == pytest.approx(got2["r"])
    base = schema.normalize({"id": "b", "hypothesis": "baseline unchanged here"})
    dl = nested_trade(three, family="dline")
    assert replay.replay_trade(dl, c, mk, 0) == replay.replay_trade(dl, base, mk, 0)


def test_fractions_enforce_live_checks():
    mk = market(flat_rows(20))
    # 15% at 1R + 35% at 1.5R + 20% at 2R = 0.975R of reward < 1R of risk: refused
    ladder = [(101.0, 0.15), (101.5, 0.5), (102.0, 0.2)]
    c = runner(fractions=[0.15, 0.35, 0.2])
    got = replay.replay_trade(nested_trade(ladder), c, mk, 0)
    assert not got["taken"] and got["reason"] == "live_checks"


# ----------------------------------------------------------------------------- ATR trail (B)


def test_atr_trail_from_best_price_since_entry():
    rows = flat_rows(3) + [(100.0, 103.5, 100.0, 103.0)] + flat_rows(16, 103.0) \
        + [(103.0, 103.0, 100.4, 100.4)] + flat_rows(30, 100.4)
    mk = market(rows)
    got = sim(mk, {"trail": "atr"})
    assert mk.atr("15m")[29] == pytest.approx(1.0)
    assert got["fills"][-1][3] and got["fills"][-1][2] == pytest.approx(103.5 - 3.0)
    assert got["fills"][-1][1] == pytest.approx(0.15) and got["fills"][-1][0] == T0 + 21 * MIN
    base = sim(mk, {})
    assert not base["fills"][-1][3]  # 5-candle trail at 99.5: still open at the end


def test_atr_trail_follows_new_best_at_candle_close_only_and_never_loosens():
    # minute 5 makes a new best 104.2: the trail moves to 101.2 at the close of the 15m candle
    # (minute 15), not inside it; a dip to 101.0 at minute 10 is above the old 100.5 stop.
    rows = flat_rows(3) + [(100.0, 103.5, 100.0, 103.0), (103.0, 103.0, 103.0, 103.0),
                           (103.0, 104.2, 103.0, 104.0)] + flat_rows(4, 104.0) \
        + [(104.0, 104.0, 101.0, 101.1)] + flat_rows(10, 101.1) + [(101.1, 101.1, 101.15, 101.15)] \
        + flat_rows(30, 101.15)
    mk = market(rows)
    got = sim(mk, {"trail": "atr"})
    assert got["fills"][-1][3] and got["fills"][-1][2] == pytest.approx(101.1)  # gapped: the open
    assert got["fills"][-1][0] == T0 + 16 * MIN


def test_atr_trail_short_mirror():
    rows = flat_rows(3) + [(100.0, 100.0, 96.5, 97.0)] + flat_rows(16, 97.0) \
        + [(97.0, 99.6, 97.0, 99.6)] + flat_rows(30, 99.6)
    got = sim(market(rows), {"trail": "atr"}, sign=SHORT, s=101.0, ladder=[(99.0, 0.5), (98.0, 0.35)])
    assert got["fills"][-1][3] and got["fills"][-1][2] == pytest.approx(96.5 + 3.0)


# ----------------------------------------------------------------------------- extension (C)


def ext_rows():
    # spike, then at minute 30 the price reaches 104.2, then drops below the 5-candle trail (99.5)
    return flat_rows(3) + [(100.0, 103.5, 100.0, 103.0)] + flat_rows(26, 103.0) \
        + [(103.0, 104.2, 103.0, 104.0)] + flat_rows(10, 104.0) + [(104.0, 104.0, 99.0, 99.0)] \
        + flat_rows(10, 99.0)


def test_ext_half_fills_half_the_runner_at_the_extension():
    mk = market(ext_rows())
    got = sim(mk, {"ext_half": True}, ext_price=104.0)
    ext_fill = got["fills"][-2]
    assert ext_fill[2] == 104.0 and ext_fill[1] == pytest.approx(0.075) and not ext_fill[3]
    assert ext_fill[0] == T0 + 31 * MIN
    assert got["fills"][-1][3] and got["fills"][-1][1] == pytest.approx(0.075)
    base = sim(mk, {})
    assert got["r"] > base["r"]
    # no extension, or one not beyond the last target: the baseline
    assert sim(mk, {"ext_half": True}, ext_price=None) == base
    assert sim(mk, {"ext_half": True}, ext_price=101.5) == base
    # without ext_half the price is ignored
    assert sim(mk, {}, ext_price=104.0) == base


def test_ext_half_stop_first_inside_a_minute():
    rows = flat_rows(3) + [(100.0, 103.5, 100.0, 103.0)] + flat_rows(26, 103.0) \
        + [(103.0, 104.2, 99.0, 99.0)] + flat_rows(10, 99.0)
    got = sim(market(rows), {"ext_half": True}, ext_price=104.0)
    assert got["fills"][-1][3] and got["fills"][-1][1] == pytest.approx(0.15)


def test_ext_half_via_replay_trade_uses_market_ext_by_trade_id():
    ladder = [(101.0, 0.5), (102.0, 0.35)]
    c = runner(ext_half=True)
    with_ext = replay.replay_trade(nested_trade(ladder, tid="a"), c, market(ext_rows(), {"a": 104.0}), 0)
    without = replay.replay_trade(nested_trade(ladder, tid="b"), c, market(ext_rows(), {"a": 104.0}), 0)
    assert with_ext["r"] > without["r"]


# ----------------------------------------------------------------------------- time stop (D)


def test_time_stop_after_12_closed_candles_without_new_best():
    mk = market(spike_rows(after=103.0))
    got = sim(mk, {"time_stop": True}, slip_bps=3)
    # best made in 15m candle 30 (minutes 0-14); candles 31..42 closed -> exit at minute 195 open
    assert got["fills"][-1][3] and got["fills"][-1][0] == T0 + 196 * MIN - MIN
    assert got["fills"][-1][2] == pytest.approx(103.0) and got["fills"][-1][1] == pytest.approx(0.15)
    assert not sim(mk, {})["fills"][-1][3]


def test_time_stop_resets_on_a_new_best():
    rows = spike_rows(after=103.0)
    rows[100] = (103.0, 103.6, 103.0, 103.0)  # new best in candle 36 (minutes 90-104)
    got = sim(market(rows), {"time_stop": True})
    assert got["fills"][-1][0] == T0 + 285 * MIN  # candles 37..48 closed -> minute 285


def test_time_stop_short_and_no_lookahead_into_open_candle():
    rows = flat_rows(3) + [(100.0, 100.0, 96.5, 97.0)] + flat_rows(396, 97.0)
    got = sim(market(rows), {"time_stop": True}, sign=SHORT, s=101.0, ladder=[(99.0, 0.5), (98.0, 0.35)])
    assert got["fills"][-1][0] == T0 + 195 * MIN
    # a new best inside the candle that closes at minute 195 (minute 194) resets the count
    rows[194] = (97.0, 97.0, 96.4, 97.0)
    got = sim(market(rows), {"time_stop": True}, sign=SHORT, s=101.0, ladder=[(99.0, 0.5), (98.0, 0.35)])
    assert got["fills"][-1][0] == T0 + 375 * MIN
    assert np.isfinite(got["r"])
