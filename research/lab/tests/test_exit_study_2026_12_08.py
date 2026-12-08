"""The owner-confirmed exit study of 8 Dec 2026 (PREREG_exit_study_2026-12-08.md): the TP3 cap,
the maximum stop distance, the 4h-trend filter limited to some families and timeframes, and the
resting limit entry at the signal close for Nested. Every option is off unless a candidate asks
for it, so every earlier candidate keeps its hash and replays exactly as before.
"""

from __future__ import annotations

import os

import pytest
import run as runner
from conftest import HOUR, MIN, T0, flat_rows, make_market
from test_entry_extension import at, cand, minutes, nested_trade

import replay
import schema
import store
from bt3y_common import MAKER, TAKER

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
NEW_KEYS = {"tp3_cap_r", "limit_entry"}
NEW_FILTERS = {"max_stop_pct"}
LIMIT = {"price": "signal_close", "until": "signal_expiry", "families": ["nested"]}


# ------------------------------------------------------------------ the record stays as it was


def test_every_candidate_on_the_leaderboard_keeps_its_hash_and_carries_no_new_key():
    rows = store.read_leaderboard(os.path.join(LAB, "leaderboard.csv"))[:57]  # every row before 8 Dec
    assert len(rows) == 56 or len(rows) == 57
    for row in rows:
        c = schema.load_candidate(os.path.join(LAB, "candidates", f"{row['candidate_id']}.json"))
        assert schema.candidate_hash(c) == row["candidate_hash"], row["candidate_id"]
        assert not NEW_KEYS & set(c) and not NEW_FILTERS & set(c["filters"]), row["candidate_id"]
        if "trend_4h" in c["filters"]:
            assert c["filters"]["trend_4h"] is True  # the plain form keeps its normalized value


# ------------------------------------------------------------------ schema


def test_the_new_options_validate_and_are_absent_unless_used():
    plain = cand()
    assert not NEW_KEYS & set(plain) and plain["filters"] == {}
    assert cand(tp3_cap_r=3)["tp3_cap_r"] == 3.0
    assert cand(filters={"max_stop_pct": 3})["filters"] == {"max_stop_pct": 3.0}
    scoped = cand(filters={"trend_4h": {"families": ["nested", "dline"], "timeframes": ["1h", "30m"]}})
    assert scoped["filters"]["trend_4h"] == {"families": ["dline", "nested"], "timeframes": ["1h", "30m"]}
    assert cand(filters={"trend_4h": True})["filters"] == {"trend_4h": True}
    assert cand(filters={"trend_4h": False})["filters"] == {}
    lim = cand(limit_entry=LIMIT)
    assert lim["limit_entry"] == LIMIT and schema.needs_entry_detail(lim) and not schema.admits_refused(lim)
    assert not schema.needs_entry_detail(cand(tp3_cap_r=3))
    bad = [
        {"tp3_cap_r": 0.1}, {"tp3_cap_r": "3"}, {"tp3_cap_r": 3, "legs": [0.2, 0.5, 0.2]},
        {"tp3_cap_r": 3, "tp": {"mode": "fixed_r", "r": [1, 2, 3]}}, {"tp3_cap_r": 3, "tp2_min_gap_r": 0.3},
        {"tp3_cap_r": 3, "limit_entry": LIMIT}, {"tp3_cap_r": 3, "tp1_shift": 0.1},
        {"filters": {"max_stop_pct": 0}}, {"filters": {"max_stop_pct": True}},
        {"filters": {"trend_4h": {"families": ["nested"]}}},
        {"filters": {"trend_4h": {"families": ["sfp"], "timeframes": ["1h"]}}},
        {"filters": {"trend_4h": {"families": ["nested"], "timeframes": ["4h"]}}},
        {"filters": {"trend_4h": "yes"}},
        {"limit_entry": {**LIMIT, "price": "break"}}, {"limit_entry": {**LIMIT, "until": "4_bars"}},
        {"limit_entry": {**LIMIT, "families": ["dline"]}}, {"limit_entry": {**LIMIT, "extra": 1}},
        {"limit_entry": LIMIT, "entry": {"max_break_distance_r": 0.5, "beyond": "skip"}},
        {"limit_entry": LIMIT, "legs": [0.3, 0.4, 0.2]},
    ]
    for body in bad:
        with pytest.raises(schema.CandidateError):
            cand(**body)


# ------------------------------------------------------------------ filters


def test_max_stop_distance_skips_only_stops_more_than_that_far():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    rule = cand(filters={"max_stop_pct": 3})
    assert replay.replay_trade(nested_trade([104.0, 106.0], stop=98.0), rule, mk, 3)["taken"]  # 2%
    assert replay.replay_trade(nested_trade([104.0, 106.0], stop=97.0, brk=96.0), rule, mk, 3)["taken"]  # 3%
    far = nested_trade([104.0, 106.0], stop=96.9, brk=96.0)
    assert replay.replay_trade(far, rule, mk, 3)["reason"] == "filter_max_stop_pct"
    short = nested_trade([96.0], entry=100.0, stop=103.5, close=100.0, brk=101.0)
    assert replay.replay_trade(short, rule, mk, 3)["reason"] == "filter_max_stop_pct"


def test_the_scoped_trend_filter_leaves_the_other_timeframes_and_families_alone():
    mk = make_market(flat_rows(400 * 60), n_bars=400)  # flat 4h closes: not above the EMA, a long is against
    assert replay.trend_4h(mk, T0 + 250 * HOUR) == -1
    rule = cand(filters={"trend_4h": {"families": ["nested", "dline"], "timeframes": ["30m", "1h"]}})
    plain = cand(filters={"trend_4h": True})
    n1h = nested_trade([104.0, 106.0], entry_ms=T0 + 250 * HOUR)
    n15 = {**n1h, "tf": "15m"}
    d1h = {**n1h, "family": "dline", "x": None}
    assert replay.replay_trade(n1h, rule, mk, 3)["reason"] == "filter_trend_4h"
    assert replay.replay_trade(d1h, rule, mk, 3)["reason"] == "filter_trend_4h"
    assert replay.replay_trade(n15, rule, mk, 3)["taken"]  # Nested 15m: not in scope
    assert replay.replay_trade(n15, plain, mk, 3)["reason"] == "filter_trend_4h"  # the plain form: every trade
    live = {**n1h, "family": "live", "x": None}
    assert replay.replay_trade(live, rule, mk, 3)["taken"]


# ------------------------------------------------------------------ TP3 cap


def test_tp3_moves_to_the_cap_only_when_its_level_is_further_and_never_before_tp2():
    far = nested_trade([104.0, 110.0])  # risk 2: TP1 101.5, TP2 104, TP3 110; 3R = 106
    assert replay.cap_tp3([tuple(x) for x in far["ladder"]], far, 3.0) == [(101.5, 0.15), (104.0, 0.5), (106.0, 0.2)]
    near = nested_trade([104.0, 105.0])
    assert replay.cap_tp3([tuple(x) for x in near["ladder"]], near, 3.0) == [tuple(x) for x in near["ladder"]]
    beyond = nested_trade([107.0, 110.0])  # TP2 already beyond 3R: TP3 fills with TP2
    assert replay.cap_tp3([tuple(x) for x in beyond["ladder"]], beyond, 3.0)[2] == (107.0, 0.2)
    two = nested_trade([104.0])
    assert replay.cap_tp3([tuple(x) for x in two["ladder"]], two, 3.0) == [tuple(x) for x in two["ladder"]]
    short = nested_trade([96.0, 90.0], entry=100.0, stop=102.0, brk=101.0)
    assert replay.cap_tp3([tuple(x) for x in short["ladder"]], short, 3.0)[2] == (94.0, 0.2)


def test_a_capped_trade_takes_its_third_target_at_the_cap():
    t = nested_trade([104.0, 110.0])
    rows = minutes(300 * 60)
    at(rows, t, 10, 100.0, 106.2, 100.0, 106.0)  # through TP1, TP2 and the 3R cap, short of the level
    at(rows, t, 20, 106.0, 106.0, 97.0, 97.5)  # then down through the stop
    mk = make_market(rows, n_bars=300)
    base = replay.replay_trade(t, runner.BASELINE, mk, 0)
    capped = replay.replay_trade(t, cand(tp3_cap_r=3), mk, 0)
    assert base["hits"] == 2 and capped["hits"] == 3
    assert capped["ladder"][2] == (106.0, 0.2) and capped["r"] > base["r"]


# ------------------------------------------------------------------ limit entry at the signal close


def impulse_market(rows, trade, impulse_bar: int):
    """Flat bars with the trade's break level as the high of one 1h candle (the impulse)."""
    mk = make_market(rows, n_bars=300)
    mk.bars["1h"]["h"][impulse_bar] = trade["x"]["break"]
    return mk


def test_the_signal_expiry_is_the_impulse_candle_close_plus_24_candles():
    t = nested_trade([104.0, 106.0], brk=99.5)  # signal at the close of 1h candle 99
    mk = impulse_market(flat_rows(300 * 60), t, 95)
    assert replay.signal_expiry_ms(mk, t) == T0 + (96 + 24) * HOUR
    assert replay.signal_expiry_ms(make_market(flat_rows(300 * 60), n_bars=300), t) is None
    too_old = impulse_market(flat_rows(300 * 60), t, 99 - 24)  # outside the confirmation window
    assert replay.signal_expiry_ms(too_old, t) is None


def test_the_limit_fills_only_when_price_trades_through_the_signal_close_before_expiry():
    t = nested_trade([104.0, 106.0], brk=99.5, close=100.0)
    rows = minutes(300 * 60)
    assert replay.signal_limit_fill(impulse_market(rows, t, 95), t) == "limit_not_filled"  # touches only
    rows = minutes(300 * 60)
    at(rows, t, 20 * 60 - 1, 100.0, 100.0, 99.9, 100.0)  # last minute before the expiry (T0 + 120h)
    assert replay.signal_limit_fill(impulse_market(rows, t, 95), t) == (t["entry_ms"] + (20 * 60 - 1) * MIN, 100.0)
    rows = minutes(300 * 60)
    at(rows, t, 20 * 60, 100.0, 100.0, 99.9, 100.0)  # at the expiry: too late
    assert replay.signal_limit_fill(impulse_market(rows, t, 95), t) == "limit_not_filled"
    rows = minutes(300 * 60)
    at(rows, t, 5, 99.8, 99.9, 99.7, 99.8)  # opens through the limit: filled at the open
    assert replay.signal_limit_fill(impulse_market(rows, t, 95), t) == (t["entry_ms"] + 5 * MIN, 99.8)
    short = nested_trade([96.0], entry=100.0, stop=102.0, close=100.0, brk=100.5)
    rows = minutes(300 * 60)
    at(rows, short, 7, 100.0, 100.05, 100.0, 100.0)
    mk = make_market(rows, n_bars=300)
    mk.bars["1h"]["l"][97] = 100.5
    assert replay.signal_limit_fill(mk, short) == (short["entry_ms"] + 7 * MIN, 100.0)


def test_a_limit_trade_pays_the_maker_fee_on_entry_and_other_families_keep_the_market_entry():
    t = nested_trade([104.0, 106.0], brk=99.5, close=100.0, entry=100.2)  # market entry at the next open
    rule = cand(limit_entry=LIMIT)
    rows = minutes(300 * 60, price=100.2)
    at(rows, t, 3, 100.2, 100.2, 99.95, 100.0)  # fills at 100.0
    at(rows, t, 30, 100.0, 100.0, 97.9, 98.0)  # then the stop (98)
    mk = impulse_market(rows, t, 95)
    got = replay.replay_trade(t, rule, mk, 3)
    assert got["taken"] and got["entry"] == 100.0 and got["entry_ms"] == t["entry_ms"] + 3 * MIN
    assert got["ladder"][0] == (pytest.approx(101.5), 0.15)  # rebuilt from the fill: 0.75R of 2.0
    stop_fill = 98.0 * (1 - 3 / 10_000)
    assert got["r"] == pytest.approx(((stop_fill - 100.0) - 100.0 * MAKER - stop_fill * TAKER) / 2.0, abs=1e-9)
    assert replay.replay_trade(t, rule, impulse_market(minutes(300 * 60, 100.2), t, 95), 3)["reason"] == \
        "limit_not_filled"
    dline = {**t, "family": "dline"}
    assert replay.replay_trade(dline, rule, mk, 3) == replay.replay_trade(dline, runner.BASELINE, mk, 3)
    for other in (runner.BASELINE, cand(tp3_cap_r=3), cand(filters={"max_stop_pct": 3})):
        a = replay.replay_trade(t, other, mk, 3)
        assert "entry" not in a and a["taken"]
