"""The owner-confirmed TP placement and planned-reward floor of 9 Dec 2026
(PREREG_tp_placement_2026-12-09.md): ``tp_place`` (Nested TP1 at another R, TP2 at the second
qualifying level) and ``planned_reward_floor`` (the live 1:1 check with a higher floor). Both are
off unless a candidate asks for them, so every earlier candidate keeps its hash and replays as
before.
"""

from __future__ import annotations

import os
import random

import pytest
from conftest import flat_rows, make_market
from test_entry_extension import cand, dline_trade, nested_trade, refused_trade

import replay
import schema
import store
from bt3y_common import live_checks

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
NEW_KEYS = {"tp_place", "planned_reward_floor"}


def same(got, want) -> bool:
    """Ladders equal to the float rounding of ``ladder_for`` (round(p / tick) * tick)."""
    return len(got) == len(want) and all(
        abs(gp - wp) < 1e-9 and abs(gf - wf) < 1e-12 for (gp, gf), (wp, wf) in zip(got, want, strict=True))


# ------------------------------------------------------------------ the record stays as it was


def test_every_candidate_on_the_leaderboard_keeps_its_hash_and_carries_no_new_key():
    rows = store.read_leaderboard(os.path.join(LAB, "leaderboard.csv"))[:65]  # every row before 9 Dec
    assert len(rows) == 65
    for row in rows:
        c = schema.load_candidate(os.path.join(LAB, "candidates", f"{row['candidate_id']}.json"))
        assert schema.candidate_hash(c) == row["candidate_hash"], row["candidate_id"]
        assert not NEW_KEYS & set(c), row["candidate_id"]


# ------------------------------------------------------------------ schema


def test_the_new_options_validate_and_are_absent_unless_used():
    plain = cand()
    assert not NEW_KEYS & set(plain)
    p1 = cand(tp_place={"tp1_r": 1.0}, admit_refused=True)
    assert p1["tp_place"] == {"tp1_r": 1.0, "tp2": "first"} and p1["admit_refused"] is True
    assert schema.needs_entry_detail(p1) and schema.admits_refused(p1)
    p3 = cand(tp_place={"tp2": "second"})
    assert p3["tp_place"] == {"tp1_r": 0.75, "tp2": "second"} and not schema.admits_refused(p3)
    floor = cand(planned_reward_floor=1.25)
    assert floor["planned_reward_floor"] == 1.25
    assert not schema.needs_entry_detail(floor) and not schema.admits_refused(floor)
    hashes = {schema.candidate_hash(c) for c in (plain, p1, p3, floor, cand(tp_place={"tp1_r": 1.0}))}
    assert len(hashes) == 5
    bad = [
        {"tp_place": {}}, {"tp_place": {"tp1_r": 0.75}}, {"tp_place": {"tp1_r": 0.75, "tp2": "first"}},
        {"tp_place": {"tp1_r": 0.1}}, {"tp_place": {"tp1_r": "1"}}, {"tp_place": {"tp2": "third"}},
        {"tp_place": {"tp1_r": 1.0, "x": 1}}, {"tp_place": {"tp1_r": 1.0}, "legs": [0.2, 0.5, 0.2]},
        {"tp_place": {"tp1_r": 1.0}, "tp2_min_gap_r": 0.3}, {"tp_place": {"tp1_r": 1.0}, "tp3_cap_r": 3},
        {"tp_place": {"tp1_r": 1.0}, "planned_reward_floor": 1.25},
        {"tp_place": {"tp1_r": 1.0}, "admit_refused": "yes"},
        {"planned_reward_floor": 0.9}, {"planned_reward_floor": True},
        {"planned_reward_floor": 1.25, "admit_refused": True},
        {"planned_reward_floor": 1.25, "tp1_shift": 0.1},
        {"admit_refused": True},  # still needs tp2_min_gap_r or tp_place
    ]
    for body in bad:
        with pytest.raises(schema.CandidateError):
            cand(**body)


# ------------------------------------------------------------------ ladders


def test_the_default_placement_is_the_stored_ladder():
    for sign, stop in ((1, 98.0), (-1, 102.0)):
        levels = [100 + sign * d for d in (2.0, 5.0, 1.2, 7.0)]
        t = nested_trade(levels, stop=stop, brk=100 - sign * 1.1)
        assert replay.placed_ladder(t, 100.0) == [tuple(leg) for leg in t["ladder"]]
    d = dline_trade()
    assert same(replay.placed_ladder(d, 100.0, 1.5), [(103.0, 0.15), (106.0, 0.5), (109.0, 0.2)])


def test_tp1_further_out_rebuilds_tp2_and_tp3_from_it():
    # risk 2: TP1 0.75R = 101.5, 1.0R = 102.0, 1.5R = 103.0
    t = nested_trade([101.8, 103.5, 105.0])
    assert same(t["ladder"], [[101.5, 0.15], [101.8, 0.5], [103.5, 0.2]])
    # at 1.0R the level 101.8 is no longer beyond TP1: TP2 moves to the next level
    assert same(replay.placed_ladder(t, 100.0, 1.0), [(102.0, 0.15), (103.5, 0.5), (105.0, 0.2)])
    assert same(replay.placed_ladder(t, 100.0, 1.5), [(103.0, 0.15), (103.5, 0.5), (105.0, 0.2)])
    # no level left beyond TP1: the live fallback TP1 + 1R at 70%, from the new TP1
    assert same(replay.placed_ladder(nested_trade([101.8]), 100.0, 1.0), [(102.0, 0.15), (104.0, 0.7)])
    short = nested_trade([98.2, 96.5, 95.0], stop=102.0, brk=101.1)
    assert same(replay.placed_ladder(short, 100.0, 1.0), [(98.0, 0.15), (96.5, 0.5), (95.0, 0.2)])


def test_tp2_at_the_second_level_skips_only_the_nearest():
    t = nested_trade([101.8, 103.5, 105.0, 107.0])
    assert same(replay.placed_ladder(t, 100.0, tp2="second"), [(101.5, 0.15), (103.5, 0.5), (105.0, 0.2)])
    two = nested_trade([101.8, 103.5])  # TP3 from the third level: none, so TP2 70% (live fallback)
    assert same(replay.placed_ladder(two, 100.0, tp2="second"), [(101.5, 0.15), (103.5, 0.7)])
    one = nested_trade([101.8])  # fewer than two levels: the live ladder stands
    assert replay.placed_ladder(one, 100.0, tp2="second") == [tuple(leg) for leg in one["ladder"]]
    # levels that round to the same tick are one level
    dup = nested_trade([101.81, 101.79, 103.5, 105.0])
    assert same(replay.placed_ladder(dup, 100.0, tp2="second"), [(101.5, 0.15), (103.5, 0.5), (105.0, 0.2)])
    # P1 and P3 together: TP1 at 1R, then the second level beyond it
    both = nested_trade([101.8, 103.5, 105.0, 107.0])
    assert same(replay.placed_ladder(both, 100.0, 1.0, "second"), [(102.0, 0.15), (105.0, 0.5), (107.0, 0.2)])


def test_a_dline_ladder_keeps_tp1_and_moves_tp2_to_its_tp3():
    d = dline_trade()
    assert same(replay.placed_ladder(d, 100.0, tp2="second"), [(103.0, 0.15), (109.0, 0.7)])
    two = dline_trade(ladder=[[103.0, 0.15], [106.0, 0.7]])
    assert same(replay.placed_ladder(two, 100.0, 1.0, "second"), [(103.0, 0.15), (106.0, 0.7)])


def test_replay_trades_the_placed_ladder_and_admits_a_refused_signal_only_when_it_passes():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    t = nested_trade([101.8, 103.5, 105.0])
    got = replay.replay_trade(t, cand(tp_place={"tp1_r": 1.0}), mk, 3)
    assert got["taken"] and same(got["ladder"], [(102.0, 0.15), (103.5, 0.5), (105.0, 0.2)])
    r = refused_trade()  # levels 101.7, 103, 104; first-level TP2 101.7 fails the 1:1 check
    assert replay.replay_trade(r, cand(tp_place={"tp1_r": 1.0}), mk, 3)["reason"] == "refused_planned_reward"
    got = replay.replay_trade(r, cand(tp_place={"tp1_r": 1.0}, admit_refused=True), mk, 3)
    assert got["taken"] and same(got["ladder"], [(102.0, 0.15), (103.0, 0.5), (104.0, 0.2)])
    weak = {**nested_trade([101.7, 101.9], brk=99.5), "refused": "reward_below_risk"}
    assert replay.replay_trade(weak, cand(tp_place={"tp2": "second"}, admit_refused=True), mk, 3)[
        "reason"] == "not_admitted"


# ------------------------------------------------------------------ the floor


def test_the_floor_at_1r_is_the_live_check_and_a_higher_floor_refuses_more():
    rnd = random.Random(7)
    for _ in range(2000):
        sign = rnd.choice((1, -1))
        stop = 100.0 - sign * rnd.uniform(0.5, 4.0)
        prices = sorted(100.0 + sign * rnd.uniform(0.3, 9.0) for _ in range(3))
        prices = prices if sign > 0 else prices[::-1]
        ladder = list(zip(prices, (0.15, 0.5, 0.2), strict=True))
        live = live_checks(sign, 100.0, stop, ladder) == "reward_below_risk"
        assert replay.below_planned_reward_floor(sign, 100.0, stop, ladder, 1.0) == live
        if live:
            assert replay.below_planned_reward_floor(sign, 100.0, stop, ladder, 1.25)
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    t = nested_trade([102.6, 104.6])  # planned reward about 1.12R from the zone edge
    assert replay.replay_trade(t, cand(planned_reward_floor=1.0), mk, 3)["taken"]
    assert replay.replay_trade(t, cand(planned_reward_floor=1.25), mk, 3)["reason"] == "planned_reward_floor"
    wide = nested_trade([104.0, 107.0])  # about 1.69R
    assert replay.replay_trade(wide, cand(planned_reward_floor=1.5), mk, 3)["taken"]
