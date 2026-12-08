"""The entry extension (PREREG_entry_targets_2026-12-06.md): per-trade entry detail, the TP2 gap
rule, the entry-distance rules, the planned-reward reference and the "refused by planned reward"
companion set. Everything is off unless a candidate asks for it: earlier candidate hashes and
earlier results stay exactly as they were.
"""

from __future__ import annotations

import copy
import glob
import hashlib
import json
import os
import sys

import pytest
import run as runner
import test_run_e2e as e2e
from conftest import HOUR, MIN, T0, flat_rows, make_market

import entry_targets_report
import replay
import schema
import store
from bt3y_common import MAKER, TAKER, live_checks

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
REPO = os.path.abspath(os.path.join(LAB, "..", ".."))
GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden_before_entry_extension.json")
BASE = {"id": "x", "hypothesis": "a plain-words sentence"}

# Every candidate on the leaderboard before the extension, with the hash its rows carry.
PINNED = {
    "filter-opposing-level-1r": "e94b33edfcc46cf95914bedc14f3c14baff12971df62427b38f7eb0e105af86a",
    "filter-trend-4h": "05caadabdea97089c43b57d3ed91cf7bd7b71d010f8e95759665dbb9fc9c79b8",
    "legs-front-loaded": "bddc6984541b48388b94947e8e71e0e4a007708b2b74f85c268254825478d31a",
    "runner-atr-trail": "adf6f95a23cd4516f061c408743f88ad3cf81c62a019f0db3b49a4f847530aaf",
    "runner-ext-half": "502d93187eba08eb17c0f4df5219603442e3960852fb49aa451d7b2017d4c0e0",
    "runner-giveback-lock": "6944c2bac5343c409b009df7657d06c7abd3aa6e378cd06e37ebe239e30240c1",
    "runner-giveback-lock-be": "355e6435565cb91dad03fb5fe08b2107a23744ce310e2143e218e2ee4e497a28",
    "runner-legs-bigger": "10f88234172c275b03c0693c670aecb17b111ab0e719a4ebfca6517377feb985",
    "runner-swing-from-tp2": "2ddf88602b84586601247b4c297f0f80999876539aeebca23c9a2cc57f90c681",
    "runner-swing-from-tp2-be": "320a2892c97e2fad9caa25433a380d8e16ca82c11e70954be89997ca5905ecf6",
    "runner-swing-x4": "84acc7d4b98ec501d839f2846aec112c8d9fb3dafdb246afa15f2f05ade387b6",
    "runner-swing-x4-be": "17d131f9ddee41f3dbc08f80588bea3c7038f61edfada595a893ec31bdce4828",
    "runner-time-stop": "a451879000817f7313f9c38d3ff1dfc308da94f6aa52559e78509caa67f00d04",
    "stop-be-after-tp1": "0a89840ffd743c5662f0a4c00a90d7a87421405c6a120f2cdaa5e56eaaf98297",
    "stop-be-after-tp2": "7304a45b2eae771cd1c859d92ab5f5fbc58d2c3ecf52b5feb741b83854e684ff",
    "stop-be-at-1r": "68b9e220cc5ede2e3da40bea3d83418a099f4e5078976e31593201ea8ab18577",
    "stop-be-on-close-beyond-tp1": "daba30bbfd27d52163f1f99050870b40f27e1ad081a44c9a9202d0fb3a2ced9b",
    "stop-minus-half-after-tp1": "18708def3f27d18e27735ab7619d38d6d399136bea807672f8449190e5d83095",
    "stop-struct-no-be-swing-from-tp2": "fc7429c4bd1ed545a6594e7c3b6ef5f4648e456958dd71ece2de261c74c8d663",
    "stop-struct-range": "34e5b9febc160c449ad2d77266c453bc68a721f75d7951c52a772e30e0e09729",
    "stop-struct-step-lock": "f1b81ea4856261ca84a2532bc205370493b2596fbf25687c56b00472c00b71ae",
    "stop-struct-swing-htf": "5e80be1290586bd4b021bfa64160782228020def7e4be1a36889dc0cd91f7aa1",
    "stop-struct-swing-trade": "434877d9e50522b21a5a0e7baa8da9ca620f01d3f28320fd1037633938a443c6",
    "tp-fixed-075-15-3": "cedda95ecee33918336b19243652820045561cbc9c5aabde5a824aa34573fef0",
    "tp-swing-1h-bounded": "51d3284f235c05f86f5005f6fb67a96310e4ff9be7a70cbedd7a7d8918e401dc",
    "tp1-30-minus-half": "de16af02ff5054540206c04f142f56d20ab91dbb2ce96addfd4fd91bfac1bc82",
    "tp2-time-exit-12": "387827137337237cea7c00180504b410da75cc77eec8aec8d525c1049aec2cc4",
}
EXTENSION_KEYS = {"tp2_min_gap_r", "admit_refused", "entry", "planned_reward"}
# The first 48 rows of the leaderboard (every run before the extension) and their result files.
ROWS_BEFORE_SHA256 = "e55aef64eb1e62b8ac8bf9c540c7aabfadc00cf900031fe1b97d24c348d8d3ce"
BASELINE_HASH = "6ce5fc935b553f0c2216f4e2cfad063d008d94e0d6d0cc2bd1dea9aafc08881f"
RESULTS_BEFORE = "RESULTS_BEFORE_ENTRY_EXTENSION.sha256"


# ------------------------------------------------------------------ the record stays as it was


def test_every_earlier_candidate_keeps_its_hash_and_carries_no_extension_key():
    for cid, digest in PINNED.items():
        cand = schema.load_candidate(os.path.join(LAB, "candidates", f"{cid}.json"))
        assert schema.candidate_hash(cand) == digest, cid
        assert not EXTENSION_KEYS & set(cand), cid
        assert not schema.needs_entry_detail(cand) and not schema.admits_refused(cand)
    rows = store.read_leaderboard(os.path.join(LAB, "leaderboard.csv"))[:48]
    assert {r["candidate_id"]: r["candidate_hash"] for r in rows} == PINNED
    assert schema.candidate_hash(runner.BASELINE) == BASELINE_HASH  # the empty candidate too


def test_rows_and_result_files_logged_before_the_extension_are_untouched():
    with open(os.path.join(LAB, "leaderboard.csv"), "rb") as handle:
        first = b"".join(handle.readlines()[:49])  # the header and the 48 rows before the extension
    assert hashlib.sha256(first).hexdigest() == ROWS_BEFORE_SHA256
    with open(os.path.join(LAB, "results", RESULTS_BEFORE)) as handle:
        record = [line.split() for line in handle if line.strip()]
    assert len(record) == 163  # every file in results/ before the extension
    for digest, name in record:  # same check as: cd results && sha256sum -c <the record>
        assert store.sha256_file(os.path.join(LAB, "results", name)) == digest, name


def test_the_config_is_unchanged_and_the_sets_keep_their_fingerprints():
    _, sha = store.load_config(os.path.join(LAB, "config.json"))
    assert sha[:12] == "70c8b0e23495"  # config version 3: the extension did not touch it
    assert store.registered_set(2, "dev")["sha256"].startswith("ceb1939b66e6")
    assert store.registered_set(2, "holdout")["sha256"].startswith("481647ac3bc4")
    register = json.load(open(os.path.join(LAB, "trade_sets.json")))
    assert register["current_config"] == "70c8b0e23495" and register["current_set_version"] == 2
    for name in ("dev", "holdout"):
        entry = store.registered_set(2, name)
        assert set(entry["companions"]) == set(store.COMPANIONS)
        for kind in store.COMPANIONS:
            comp = store.registered_companion(2, name, kind)
            assert len(comp["sha256"]) == 64 and comp["sha256"] != entry["sha256"]
            assert comp["file"].startswith(os.path.splitext(entry["file"])[0] + "_")
        assert entry["companions"]["entry_detail"]["trades"] == entry["trades"]
        refused = entry["companions"]["refused_planned_reward"]
        assert refused["trades"] == sum(refused["timeframe"].values()) == sum(refused["coin"].values())
    assert store.registered_companion(1, "dev", "entry_detail") is None  # version 1 has none


def synthetic_levels(tmp_path) -> dict:
    """Scores of a fixed list of earlier-style candidates on the e2e fixture market."""
    data = str(tmp_path / "golden-data")
    e2e.make_data(data)
    trades = e2e.make_trades()
    config, _ = store.load_config(os.path.join(LAB, "config.json"))
    labels = ["P1" if t["id"].startswith("t0") else "P2" for t in trades]
    slips, rules, markets = config["slippage_bps"], config["baseline_rules"], {}
    base = runner.replay_all(trades, runner.BASELINE, data, slips, markets, rules)
    out = {}
    for name, body in GOLDEN_CANDIDATES.items():
        cand = schema.normalize({**BASE, **body})
        new = runner.replay_all(trades, cand, data, slips, markets, rules)
        out[name] = {"hash": schema.candidate_hash(cand),
                     "levels": runner.score(trades, labels, base, new, slips)}
    return json.loads(json.dumps(out))


GOLDEN_CANDIDATES = {
    "baseline": {},
    "be-after-tp1": {"stop": {"mode": "be_after_tp1"}},
    "be-at-1r": {"stop": {"mode": "be_at_r", "x": 1.0}},
    "fixed-r": {"tp": {"mode": "fixed_r", "r": [1, 2, 3]}, "legs": [0.3, 0.3, 0.2]},
    "swing-tp": {"tp": {"mode": "swing", "tf": "1h", "min_r": 0.75, "max_r": 3}},
    "runner-swing": {"stop": {"mode": "runner", "trail": "swing", "trail_tf": "x4", "trail_from": "tp2"}},
    "runner-atr-lock": {"stop": {"mode": "runner", "trail": "atr", "lock": True, "time_stop": True}},
    "structure": {"stop": {"mode": "structure", "level": "swing", "tf": "trade"}},
    "tp1-shift": {"tp1_shift": 0.15, "stop": {"mode": "minus_half_r_after_tp1"}},
    "tp2-time-exit": {"stop": {"mode": "tp2_time_exit"}},
    "filters": {"filters": {"hours_utc": {"deny": [0, 4]}, "min_opposing_level_r": {"tf": "4h", "min_r": 1}},
                "skip": {"directions": ["short"]}},
}


def test_synthetic_results_equal_the_ones_computed_before_the_extension(tmp_path):
    """The golden file was written by the harness as it was on main before the extension
    (commit 3ef75555), with this same function. Exact equality, every slippage level."""
    with open(GOLDEN) as handle:
        golden = json.load(handle)
    assert synthetic_levels(tmp_path) == golden


@pytest.mark.skipif(not os.environ.get("LAB_DATA"), reason="needs the data folder (LAB_DATA=<dir>)")
def test_every_stored_dev_result_on_the_current_set_is_reproduced_exactly():
    """Replays every stored dev v2 result with the extended harness: same numbers, exactly."""
    data = os.environ["LAB_DATA"]
    config, config_sha = store.load_config(os.path.join(LAB, "config.json"))
    trades, set_sha = store.load_trade_set(data, "dev", config)
    trades, labels, _ = runner.assign_periods(trades, config["sets"]["dev"]["periods"])
    slips, rules, markets = config["slippage_bps"], config["baseline_rules"], {}
    base = runner.replay_all(trades, runner.BASELINE, data, slips, markets, rules)
    checked = 0
    for path in sorted(glob.glob(os.path.join(LAB, "results", "*_dev.json"))):
        stored = json.load(open(path))
        if stored.get("set_sha256") != set_sha or stored.get("config_sha256") != config_sha:
            continue  # the version 1 record: another set or config
        cand = stored["candidate"]
        if schema.needs_entry_detail(cand):
            continue  # a run of the extension itself
        assert schema.candidate_hash(cand) == stored["candidate_hash"]
        new = runner.replay_all(trades, cand, data, slips, markets, rules, config["trade_set_rules"])
        levels = json.loads(json.dumps(runner.score(trades, labels, base, new, slips)))
        assert levels == stored["levels"], stored["candidate"]["id"]
        checked += 1
    assert checked >= 17


# ------------------------------------------------------------------ schema


def test_the_extension_options_validate_and_are_absent_unless_used():
    plain = schema.normalize(BASE)
    assert not EXTENSION_KEYS & set(plain)
    gap = schema.normalize({**BASE, "tp2_min_gap_r": 0.3})
    assert gap["tp2_min_gap_r"] == 0.3 and schema.needs_entry_detail(gap) and not schema.admits_refused(gap)
    skip = schema.normalize({**BASE, "entry": {"max_break_distance_r": 0.5, "beyond": "skip"}})
    assert skip["entry"] == {"max_break_distance_r": 0.5, "beyond": "skip"}
    retest = schema.normalize({**BASE, "entry": {"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 4}})
    assert retest["entry"]["retest_bars"] == 4
    ref = schema.normalize({**BASE, "planned_reward": {"reference": "next_level"}})
    assert schema.admits_refused(ref) and schema.needs_entry_detail(ref)
    live_gap = schema.normalize({**BASE, "tp2_min_gap_r": 0.3, "admit_refused": True})
    assert live_gap["admit_refused"] is True and schema.admits_refused(live_gap)
    assert schema.normalize({**BASE, "tp2_min_gap_r": 0.3, "admit_refused": False}) == gap
    hashes = {schema.candidate_hash(c) for c in (plain, gap, skip, retest, ref, live_gap)}
    assert len(hashes) == 6
    assert schema.candidate_hash(schema.normalize({**BASE, "tp2_min_gap_r": 0.4})) not in hashes
    bad = [
        {"tp2_min_gap_r": 0}, {"tp2_min_gap_r": True}, {"tp2_min_gap_r": "0.3"},
        {"entry": {"beyond": "skip"}}, {"entry": {"max_break_distance_r": 0.5}},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "skip", "retest_bars": 4}},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "retest"}},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 0}},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 4.0}},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "wait"}},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "skip", "other": 1}},
        {"planned_reward": {"reference": "tp3"}}, {"planned_reward": {"reference": "next_level", "x": 1}},
        {"tp2_min_gap_r": 0.3, "planned_reward": {"reference": "next_level"}},  # one option per candidate
        {"tp2_min_gap_r": 0.3, "tp": {"mode": "fixed_r", "r": [1, 2]}},  # needs the baseline ladder
        {"entry": {"max_break_distance_r": 0.5, "beyond": "skip"}, "legs": [0.5]},
        {"planned_reward": {"reference": "next_level"}, "tp1_shift": 0.15},
        {"admit_refused": True}, {"tp2_min_gap_r": 0.3, "admit_refused": "yes"},
        {"planned_reward": {"reference": "next_level"}, "admit_refused": True},
        {"entry": {"max_break_distance_r": 0.5, "beyond": "skip"}, "admit_refused": True},
    ]
    for body in bad:
        with pytest.raises(schema.CandidateError):
            schema.normalize({**BASE, **body})


# ------------------------------------------------------------------ replay


def nested_trade(levels, *, entry=100.0, stop=98.0, close=100.0, brk=98.9, entry_ms=T0 + 100 * HOUR, **kw):
    sign = 1 if entry > stop else -1
    t = {"id": "n1", "source": "hist", "family": "nested", "symbol": "BTCUSDT", "tf": "1h", "sign": sign,
         "signal_ms": entry_ms, "entry_ms": entry_ms, "entry": entry, "stop": stop, "be": False, "trail": 5,
         "stage": "N2", "x": {"break": brk, "close": close, "levels": levels, "anchor": stop - sign}, **kw}
    t["ladder"] = [list(leg) for leg in replay.rebuilt_ladder(t, entry)]
    return t


def cand(**body):
    return schema.normalize({**BASE, **body})


def minutes(n, price=100.0):
    return [[price, price, price, price] for _ in range(n)]


def at(rows, trade, minute, o, h, low, c):
    rows[(trade["entry_ms"] - T0) // MIN + minute] = [o, h, low, c]


def test_the_stored_levels_rebuild_the_ladder_exactly_as_the_build_does():
    from bt3y_simulate import ladder_for

    for sign, stop in ((1, 98.0), (-1, 102.0)):
        levels = [100 + sign * d for d in (2.0, 5.0, 1.2, 7.0)]  # the measured move first, then swings
        t = nested_trade(levels, stop=stop, brk=100 - sign * 1.1)
        tp1 = 100.0 + sign * 0.75 * 2.0
        assert t["ladder"] == [list(leg) for leg in ladder_for(sign, 100.0, stop, tp1, levels, [], 0.1)]
        assert [p for p, _ in t["ladder"]] == [tp1, 100 + sign * 2.0, 100 + sign * 5.0]
        assert [f for _, f in t["ladder"]] == [0.15, 0.5, 0.2]
    lone = nested_trade([101.0])  # no level beyond TP1: TP2 = TP1 + 1R at 70%
    assert lone["ladder"] == [[101.5, 0.15], [103.5, 0.7]]


def test_the_gap_rule_moves_tp2_to_the_next_level_only_when_the_first_one_is_too_close():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    close_gap = nested_trade([102.0, 105.0, 107.0])  # TP2 0.25R beyond TP1 (101.5)
    assert [p for p, _ in close_gap["ladder"]] == [101.5, 102.0, 105.0]
    rule = cand(tp2_min_gap_r=0.3)
    assert replay.rebuilt_ladder(close_gap, 100.0, min_gap_r=0.3) == [(101.5, 0.15), (105.0, 0.5), (107.0, 0.2)]
    got = replay.replay_trade(close_gap, rule, mk, 0)
    assert got["taken"] and got["ladder"] == [(101.5, 0.15), (105.0, 0.5), (107.0, 0.2)]
    wide = nested_trade([102.2, 105.0, 107.0])  # 0.35R beyond TP1: kept
    assert replay.replay_trade(wide, rule, mk, 0)["ladder"] == [tuple(leg) for leg in wide["ladder"]]
    last = nested_trade([102.0, 105.0])  # the next level becomes TP2 at 70%
    assert replay.rebuilt_ladder(last, 100.0, min_gap_r=0.3) == [(101.5, 0.15), (105.0, 0.7)]
    none = nested_trade([102.0])  # no other level: the live fallback, TP1 + 1R
    assert replay.rebuilt_ladder(none, 100.0, min_gap_r=0.3) == [(101.5, 0.15), (103.5, 0.7)]
    # the baseline and every earlier candidate ignore the detail
    for other in (runner.BASELINE, cand(stop={"mode": "be_after_tp1"})):
        assert replay.replay_trade(close_gap, other, mk, 0)["ladder"] == [tuple(leg) for leg in close_gap["ladder"]]
    short = nested_trade([98.0, 95.0, 93.0], stop=102.0, brk=101.1)
    assert replay.rebuilt_ladder(short, 100.0, min_gap_r=0.3) == [(98.5, 0.15), (95.0, 0.5), (93.0, 0.2)]


def dline_trade(**kw):
    t = {"id": "d1", "source": "hist", "family": "dline", "symbol": "BTCUSDT", "tf": "1h", "sign": 1,
         "signal_ms": T0 + 100 * HOUR, "entry_ms": T0 + 100 * HOUR, "entry": 100.0, "stop": 98.0,
         "ladder": [[103.0, 0.15], [106.0, 0.5], [109.0, 0.2]], "be": True, "trail": 5, "stage": None,
         "x": {"break": 98.8, "close": 100.0, "extreme": 106.04, "attempt": 1}, **kw}
    return t


def test_a_dline_ladder_keeps_its_structure_targets_and_moves_tp1_with_the_entry():
    t = dline_trade()
    assert replay.rebuilt_ladder(t, 100.0) == [(103.0, 0.15), (106.0, 0.5), (109.0, 0.2)]
    assert replay.rebuilt_ladder(t, 100.0, min_gap_r=0.3) == [(103.0, 0.15), (106.0, 0.5), (109.0, 0.2)]
    rules = {"dline": {"min_reward_risk_tp2": 2, "min_stop_distance_percent": 1.5}}
    # at 99.6: TP1 = halfway to the structure extreme 106.04, rounded toward the entry
    assert replay.rebuilt_ladder(t, 99.6, set_rules=rules) == [(102.8, 0.15), (106.0, 0.5), (109.0, 0.2)]
    # at 98.8 the stop is 0.81% away: under the 1.5% the build needs
    assert replay.rebuilt_ladder(t, 98.8, set_rules=rules) == "dline_stop_too_close_for_fees"
    assert replay.rebuilt_ladder(t, 98.8)[0] == (102.4, 0.15)
    short = dline_trade(sign=-1, stop=102.0, ladder=[[97.0, 0.15], [94.0, 0.7]],
                        x={"break": 101.2, "close": 100.0, "extreme": 93.96, "attempt": 1})
    assert replay.rebuilt_ladder(short, 100.4, set_rules=rules) == [(97.2, 0.15), (94.0, 0.7)]


def test_break_distance_is_measured_in_r_of_the_trade_and_the_skip_rule_uses_it():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    far = nested_trade([104.0, 106.0], brk=98.9)  # close 100, risk 2: 0.55R past the break
    near = nested_trade([104.0, 106.0], brk=99.0)  # exactly 0.5R: not "more than"
    assert replay.break_distance_r(far) == pytest.approx(0.55)
    assert replay.break_distance_r(near) == pytest.approx(0.5)
    short = nested_trade([96.0], stop=102.0, close=100.0, brk=101.2)
    assert replay.break_distance_r(short) == pytest.approx(0.6)
    rule = cand(entry={"max_break_distance_r": 0.5, "beyond": "skip"})
    got = replay.replay_trade(far, rule, mk, 3)
    assert got == {"taken": False, "reason": "entry_far_from_break", "r": 0.0, "exit_ms": None, "hits": 0,
                   "mfe_r": 0.0}
    assert replay.replay_trade(near, rule, mk, 3)["taken"]
    assert replay.replay_trade(far, runner.BASELINE, mk, 3)["taken"]
    live = {k: v for k, v in far.items() if k != "x"}  # a live demo trade has no detail: left alone
    assert replay.break_distance_r(live) is None and replay.replay_trade(live, rule, mk, 3)["taken"]


def test_the_retest_entry_fills_at_the_break_level_only_inside_its_window():
    t = nested_trade([104.0, 106.0], brk=98.9)
    rule = cand(entry={"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 4})
    rows = minutes(300 * 60)
    mk = make_market(rows, n_bars=300)
    assert replay.retest_fill(mk, t, 4) is None
    assert replay.replay_trade(t, rule, mk, 3)["reason"] == "retest_not_filled"
    # price trades back to the level in the last minute of the 4th candle: filled at the level
    rows = minutes(300 * 60)
    at(rows, t, 239, 99.5, 99.5, 98.85, 99.2)
    mk = make_market(rows, n_bars=300)
    assert replay.retest_fill(mk, t, 4) == (t["entry_ms"] + 239 * MIN, 98.9)
    assert replay.retest_fill(mk, t, 3) is None
    # one minute later is outside the window: no trade
    rows = minutes(300 * 60)
    at(rows, t, 240, 99.5, 99.5, 98.85, 99.2)
    assert replay.retest_fill(make_market(rows, n_bars=300), t, 4) is None
    # a minute that opens through the level fills at its open (never better than the open)
    rows = minutes(300 * 60)
    at(rows, t, 10, 98.7, 98.8, 98.6, 98.8)
    assert replay.retest_fill(make_market(rows, n_bars=300), t, 4) == (t["entry_ms"] + 10 * MIN, 98.7)
    short = nested_trade([96.0], stop=102.0, close=100.0, brk=101.2)
    rows = minutes(300 * 60)
    at(rows, short, 5, 100.5, 101.25, 100.4, 101.0)
    assert replay.retest_fill(make_market(rows, n_bars=300), short, 4) == (short["entry_ms"] + 5 * MIN, 101.2)


def test_a_retest_trade_is_replayed_from_its_fill_with_a_rebuilt_ladder_and_the_maker_fee():
    t = nested_trade([104.0, 106.0], brk=98.9, stop=97.0, close=100.0)  # risk 3: 0.367R... not far
    assert replay.break_distance_r(t) < 0.5
    t = nested_trade([104.0, 106.0], brk=98.2, stop=97.0)  # 0.6R past the break; retest risk 1.2
    rule = cand(entry={"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 4})
    rows = minutes(300 * 60)
    at(rows, t, 30, 99.0, 104.5, 98.1, 99.0)  # the fill minute also spikes through TP1: not counted
    for m in range(31, 200 * 60):
        at(rows, t, m, 99.0, 99.0, 99.0, 99.0)
    at(rows, t, 40, 99.0, 99.2, 99.0, 99.0)  # TP1 (98.2 + 0.9 = 99.1) is reached here
    at(rows, t, 50, 99.0, 99.0, 96.9, 97.0)  # then the stop
    mk = make_market(rows, n_bars=300)
    got = replay.replay_trade(t, rule, mk, 3)
    assert got["taken"] and got["entry"] == 98.2 and got["entry_ms"] == t["entry_ms"] + 30 * MIN
    assert got["ladder"] == [(pytest.approx(99.1), 0.15), (104.0, 0.5), (106.0, 0.2)]
    fills = got["fills"]
    assert [(ms, round(f, 2), is_stop) for ms, f, _, is_stop in fills] == [
        (t["entry_ms"] + 41 * MIN, 0.15, False), (t["entry_ms"] + 51 * MIN, 0.85, True)]
    risk, slip = 1.2, 3 / 10_000
    stop_fill = 97.0 * (1 - slip)
    pnl = 0.15 * (99.1 - 98.2) + 0.85 * (stop_fill - 98.2)
    fees = 98.2 * MAKER + 0.15 * 99.1 * TAKER + 0.85 * stop_fill * TAKER  # a limit entry: maker, no slippage
    assert got["r"] == pytest.approx((pnl - fees) / risk, abs=1e-9)
    # the stop inside the fill minute still counts (stop first)
    rows = minutes(300 * 60)
    at(rows, t, 30, 99.0, 99.0, 96.9, 97.0)
    stopped = replay.replay_trade(t, rule, make_market(rows, n_bars=300), 0)
    assert stopped["hits"] == 0 and stopped["r"] == pytest.approx(-1 - (98.2 * MAKER + 97.0 * TAKER) / 1.2)
    # a rebuilt ladder that fails the live checks is not traded (here: the fee rule on a tight stop)
    tight = nested_trade([104.0, 106.0], brk=97.25, stop=97.0)
    rows = minutes(300 * 60)
    at(rows, tight, 30, 99.0, 99.0, 97.2, 99.0)
    assert replay.replay_trade(tight, rule, make_market(rows, n_bars=300), 0)["reason"] == "live_checks"
    # the market entry of every other candidate is untouched: same result with and without the detail
    plain = {k: v for k, v in t.items() if k != "x"}
    for other in (runner.BASELINE, cand(stop={"mode": "be_after_tp1"}), cand(tp2_min_gap_r=0.3)):
        a, b = replay.replay_trade(t, other, mk, 3), replay.replay_trade(plain, other, mk, 3)
        assert a == b and "entry" not in a


def test_a_market_entry_still_pays_the_taker_fee_and_slippage():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    kw = dict(stop_mode="none", slip_bps=5)
    market = replay.simulate(mk, "1h", 1, T0 + 100 * HOUR, 100.0, 98.0, [(110.0, 0.85)], **kw)
    limit = replay.simulate(mk, "1h", 1, T0 + 100 * HOUR, 100.0, 98.0, [(110.0, 0.85)], limit_entry=True, **kw)
    assert market["net_r"] < limit["net_r"]
    assert limit["net_r"] - market["net_r"] == pytest.approx(
        (100.0 * 0.0005 + 100.0 * 1.0005 * TAKER - 100.0 * MAKER) / 2.0, abs=1e-9)


# ------------------------------------------------------------------ the refused companion set


def refused_trade(**kw):
    t = nested_trade([101.7, 103.0, 104.0], brk=99.5, **kw)
    assert live_checks(1, t["entry"], t["stop"], t["ladder"]) == "reward_below_risk"
    return {**t, "refused": "reward_below_risk"}


def test_a_refused_trade_is_taken_only_by_a_planned_reward_candidate_whose_reference_passes():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    t = refused_trade()
    for other in (runner.BASELINE, cand(stop={"mode": "be_after_tp1"}), cand(tp2_min_gap_r=0.3),
                  cand(entry={"max_break_distance_r": 0.5, "beyond": "skip"})):
        got = replay.replay_trade(t, other, mk, 3)
        assert not got["taken"] and got["reason"] == "refused_planned_reward" and got["r"] == 0.0
    rule = cand(planned_reward={"reference": "next_level"})
    ref = replay.rebuilt_ladder(t, t["entry"], skip_first=True)
    assert ref == [(101.5, 0.15), (103.0, 0.5), (104.0, 0.2)]
    assert live_checks(1, t["entry"], t["stop"], ref) is None
    got = replay.replay_trade(t, rule, mk, 3)
    assert got["taken"] and got["ladder"] == [tuple(leg) for leg in t["ladder"]]  # the first level stays TP2
    # the next level does not lift the plan to 1R: still refused
    weak = {**nested_trade([101.7, 101.9, 102.0], brk=99.5), "refused": "reward_below_risk"}
    assert replay.replay_trade(weak, rule, mk, 3)["reason"] == "not_admitted"
    # no level beyond the first-level TP2: nothing to refer to
    lone = {**nested_trade([101.7], brk=99.5), "refused": "reward_below_risk"}
    assert replay.rebuilt_ladder(lone, 100.0, skip_first=True) == "no_next_level"
    assert replay.replay_trade(lone, rule, mk, 3)["reason"] == "not_admitted"


def test_the_gap_rule_admits_a_refused_trade_only_when_its_new_ladder_passes_the_live_checks():
    mk = make_market(flat_rows(300 * 60), n_bars=300)
    rule = cand(tp2_min_gap_r=0.3, admit_refused=True)
    t = refused_trade()  # TP2 0.1R beyond TP1; the next levels are 103 and 104
    got = replay.replay_trade(t, rule, mk, 3)
    assert got["taken"] and got["ladder"] == [(101.5, 0.15), (103.0, 0.5), (104.0, 0.2)]  # trades the new ladder
    assert live_checks(1, 100.0, 98.0, got["ladder"]) is None
    assert replay.replay_trade(t, cand(tp2_min_gap_r=0.3), mk, 3)["reason"] == "refused_planned_reward"
    # the rule does not change this ladder (TP2 is 0.5R beyond TP1), so the refusal stands
    same = {**nested_trade([102.5, 102.7], brk=99.5), "refused": "reward_below_risk"}
    assert live_checks(1, 100.0, 98.0, same["ladder"]) == "reward_below_risk"
    assert replay.replay_trade(same, rule, mk, 3)["reason"] == "not_admitted"
    # the rule changes the ladder but the plan is still under 1R
    weak = {**nested_trade([101.7, 102.2, 102.4], brk=99.5), "refused": "reward_below_risk"}
    assert replay.rebuilt_ladder(weak, 100.0, min_gap_r=0.3)[1][0] == 102.2
    assert replay.replay_trade(weak, rule, mk, 3)["reason"] == "not_admitted"


def _res(taken=True, r=1.0, exit_ms=None, reason=None):
    return {"taken": taken, "reason": reason, "r": r if taken else 0.0, "exit_ms": exit_ms, "hits": 0, "mfe_r": 0.0}


def test_admitted_trades_follow_one_position_per_coin_and_can_displace_a_set_trade():
    def trade(tid, sym, hour):
        return {"id": tid, "symbol": sym, "entry_ms": hour * HOUR, "family": "nested", "tf": "1h"}

    trades = [trade("s1", "BTCUSDT", 10), trade("s2", "BTCUSDT", 30), trade("s3", "ETHUSDT", 12)]
    new = {0: [_res(exit_ms=20 * HOUR), _res(exit_ms=40 * HOUR, r=2.0), _res(exit_ms=14 * HOUR)]}
    base = copy.deepcopy(new)
    refused = [trade("r1", "BTCUSDT", 15),  # a set position is open on the coin: blocked
               trade("r2", "BTCUSDT", 25),  # free: taken, open until hour 35, so s2 is displaced
               trade("r3", "BTCUSDT", 33),  # r2 is still open: blocked
               trade("r4", "ETHUSDT", 12),  # same time as s3: the set trade goes first, r4 is blocked
               trade("r5", "ETHUSDT", 50),  # the reference check does not admit it: not a slot
               trade("r6", "ETHUSDT", 60)]  # free
    new_ref = {0: [_res(exit_ms=18 * HOUR), _res(exit_ms=35 * HOUR, r=-1.0), _res(exit_ms=36 * HOUR),
                   _res(exit_ms=13 * HOUR), _res(False, reason="not_admitted"),
                   _res(exit_ms=70 * HOUR, r=0.5)]}
    base_ref = {0: [_res(False, reason="refused_planned_reward") for _ in refused]}
    labels, ref_labels = ["P1"] * 3, ["P1"] * 6
    all_trades, all_labels, out_base, out_new, kinds, counts = runner.admit_refused(
        trades, labels, base, new, refused, ref_labels, base_ref, new_ref, [0])
    assert [t["id"] for t in all_trades] == ["s1", "s2", "s3", "r1", "r2", "r3", "r4", "r6"]
    assert kinds == ["set"] * 3 + ["admitted"] * 5 and len(all_labels) == 8
    got = {t["id"]: r for t, r in zip(all_trades, out_new[0], strict=True)}
    assert got["r1"]["reason"] == got["r3"]["reason"] == got["r4"]["reason"] == "position_open_on_coin"
    assert got["s2"] == _res(False, reason="position_open_admitted_trade")
    assert got["r2"]["taken"] and got["r6"]["taken"] and got["s1"]["taken"] and got["s3"]["taken"]
    assert counts["0"] == {"admitted_taken": 2, "admitted_blocked_by_open_position": 3, "set_trades_displaced": 1}
    assert all(not r["taken"] and r["r"] == 0.0 for r in out_base[0][3:])  # the baseline never takes them
    assert out_base[0][:3] == base[0] and new[0][1]["taken"]  # the inputs are not changed
    levels = runner.score([{**t, "symbol": t["symbol"]} for t in all_trades], all_labels, out_base, out_new, [0], kinds)
    assert levels["0"]["by_slot"]["admitted"]["slots"] == 5
    assert levels["0"]["by_slot"]["admitted"]["diff_net_r"] == pytest.approx(-0.5)
    assert levels["0"]["by_slot"]["set"]["diff_net_r"] == pytest.approx(-2.0)  # s2 lost to the displacement


# ------------------------------------------------------------------ the register and the lock


def companion_env(env):
    """The e2e fixture as a registered set version 2 with both companion files, for dev and holdout."""
    cfg = json.load(open(env["cfg"]))
    register = {"current_config": None, "versions": [{"set_version": 2, "sets": {}}], "configs": {}}
    manifest_path = os.path.join(env["data"], "trades", "manifest.json")
    manifest = json.load(open(manifest_path))
    for name in ("dev", "holdout"):
        cfg["sets"][name]["set_version"] = 2
        path = os.path.join(env["data"], "trades", f"{name}.json")
        trades = json.load(open(path))
        set_sha = store.sha256_file(path)
        detail = {}
        for t in trades:
            sign = t["sign"]
            far = t["id"].endswith(("-0", "-1", "-2", "-3"))  # 4 of 16 per period closed far past the break
            detail[t["id"]] = {"break": t["entry"] - sign * (0.6 if far else 0.2) * (t["entry"] - t["stop"]) * sign,
                               "close": t["entry"], "anchor": t["stop"],
                               "levels": [p for p, _ in t["ladder"][1:]]}
        refused = []
        for t in trades[:6]:
            sign, risk = t["sign"], (t["entry"] - t["stop"]) * t["sign"]
            ms = t["entry_ms"] + 2 * 3_600_000
            minute = (ms - e2e.D0) // MIN
            price = 100.0 * (1 + 0.00005 * minute)
            r = {**t, "id": "ref-" + t["id"], "signal_ms": ms, "entry_ms": ms, "entry": price,
                 "stop": price * (1 - sign * 0.01), "refused": "reward_below_risk"}
            r.pop("recorded_r")
            risk = (r["entry"] - r["stop"]) * sign
            levels = [price + sign * x * risk for x in (1.0, 1.3, 4.0)]
            r["x"] = {"break": price - sign * 0.2 * risk, "close": price, "anchor": r["stop"], "levels": levels}
            r["ladder"] = [list(leg) for leg in replay.rebuilt_ladder(r, price)]
            assert live_checks(sign, price, r["stop"], r["ladder"]) == "reward_below_risk"
            refused.append(r)
        comps = {}
        for kind, payload in (("entry_detail", detail), ("refused_planned_reward", refused)):
            fname = f"{name}_{kind}.json"
            fpath = os.path.join(env["data"], "trades", fname)
            json.dump({"kind": kind, "for_set_sha256": set_sha, "trades": payload}, open(fpath, "w"))
            manifest[fname] = store.sha256_file(fpath)
            comps[kind] = {"file": fname, "sha256": manifest[fname]}
        register["versions"][0]["sets"][name] = {"sha256": set_sha, "companions": comps}
    json.dump(manifest, open(manifest_path, "w"))
    json.dump(cfg, open(env["cfg"], "w"))
    register["current_config"] = store.load_config(env["cfg"])[1][:12]
    json.dump(register, open(env["reg"], "w"))
    return register


def test_candidates_of_the_extension_run_end_to_end_and_earlier_ones_do_not_read_the_companions(env_v2):
    env = env_v2
    plain = e2e.go(env, e2e.write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    assert "extension" not in plain and plain["slots"] == 32
    skip = e2e.go(env, e2e.write_cand(env, "far-skip", entry={"max_break_distance_r": 0.5, "beyond": "skip"}), "dev")
    assert skip["not_taken_reasons"] == {"entry_far_from_break": 8} and skip["slots"] == 32
    assert set(skip["extension"]) == {"entry_detail_sha256"}
    retest = e2e.go(env, e2e.write_cand(
        env, "far-retest", entry={"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 4}), "dev")
    reasons = retest["not_taken_reasons"]
    assert sum(reasons.values()) + retest["levels"]["3"]["candidate"]["trades"] == 32
    assert reasons.get("retest_not_filled", 0) >= 4  # the market only rises: the far longs never retest
    admit = e2e.go(env, e2e.write_cand(env, "admit", planned_reward={"reference": "next_level"}), "dev")
    ext = admit["extension"]
    assert ext["refused_trades"] == 6 and ext["set_slots"] == 32 and ext["admitted_slots"] == 6
    assert admit["slots"] == 38 and admit["levels"]["3"]["baseline"]["trades"] == 32
    by_slot = admit["levels"]["3"]["by_slot"]
    assert by_slot["admitted"]["slots"] == 6 and by_slot["admitted"]["base_net_r"] == 0.0
    c = ext["by_slippage"]["3"]
    assert c["admitted_taken"] + c["admitted_blocked_by_open_position"] == 6
    row = store.read_leaderboard(env["lb"])[-1]
    assert row["slots"] == "38" and row["trades_base"] == "32"
    assert row["set_sha12"] == plain["set_sha256"][:12]  # the row still names the trade set itself
    text = entry_targets_report.render({"far-skip": skip, "admit": admit})
    assert "| `far-skip` | 32 |" in text and "| `admit` | 38 |" in text
    assert "Refused signals: 6; admitted 6;" in text and "| admitted | 6 |" in text
    md = open(os.path.join(env["out"], e2e.key12(env, admit) + "_dev.md")).read()
    assert "The candidate admits 6;" in md and "| Slot |" in md
    assert "| Slot |" not in open(os.path.join(env["out"], e2e.key12(env, skip) + "_dev.md")).read()
    # an earlier candidate gives the same numbers whether or not the companion files exist
    for name in os.listdir(os.path.join(env["data"], "trades")):
        if "entry_detail" in name or "refused" in name:
            os.remove(os.path.join(env["data"], "trades", name))
    again = e2e.go(env, e2e.write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    assert again["levels"] == plain["levels"]
    with pytest.raises(store.LabError, match="companion file missing"):
        e2e.go(env, e2e.write_cand(env, "far-skip", entry={"max_break_distance_r": 0.5, "beyond": "skip"}), "dev")


@pytest.fixture
def env_v2(env):
    companion_env(env)
    return env


env = e2e.env  # the e2e fixture (a synthetic CSV market and its own register)


def test_a_companion_that_is_edited_unregistered_or_built_for_another_set_is_refused(env_v2):
    env = env_v2
    c = e2e.write_cand(env, "far-skip", entry={"max_break_distance_r": 0.5, "beyond": "skip"})
    folder = os.path.join(env["data"], "trades")
    path = os.path.join(folder, "dev_entry_detail.json")
    original = open(path).read()
    payload = json.loads(original)
    payload["trades"]["t0-0"]["break"] += 1.0
    json.dump(payload, open(path, "w"))
    with pytest.raises(store.LabError, match="does not match the manifest"):
        e2e.go(env, c, "dev")
    manifest = json.load(open(os.path.join(folder, "manifest.json")))
    manifest["dev_entry_detail.json"] = store.sha256_file(path)  # a rebuilt folder with another file
    json.dump(manifest, open(os.path.join(folder, "manifest.json"), "w"))
    with pytest.raises(store.LabError, match="not the registered entry_detail"):
        e2e.go(env, c, "dev")
    register = json.load(open(env["reg"]))
    register["versions"][0]["sets"]["dev"]["companions"]["entry_detail"]["sha256"] = manifest["dev_entry_detail.json"]
    payload["for_set_sha256"] = "0" * 64
    json.dump(payload, open(path, "w"))
    manifest["dev_entry_detail.json"] = store.sha256_file(path)
    register["versions"][0]["sets"]["dev"]["companions"]["entry_detail"]["sha256"] = manifest["dev_entry_detail.json"]
    json.dump(manifest, open(os.path.join(folder, "manifest.json"), "w"))
    json.dump(register, open(env["reg"], "w"))
    with pytest.raises(store.LabError, match="was not built for this trade set"):
        e2e.go(env, c, "dev")
    del register["versions"][0]["sets"]["dev"]["companions"]
    json.dump(register, open(env["reg"], "w"))
    with pytest.raises(store.LabError, match="no fingerprint"):
        e2e.go(env, c, "dev")
    assert store.read_leaderboard(env["lb"]) == []  # a refusal logs nothing


def test_the_holdout_lock_comes_before_any_companion_file_is_read(env_v2, monkeypatch):
    env = env_v2
    opened = []
    real = store.load_companion
    monkeypatch.setattr(store, "load_companion", lambda *a, **k: opened.append(a[1:4]) or real(*a, **k))
    c = e2e.write_cand(env, "admit", planned_reward={"reference": "next_level"})
    with pytest.raises(store.LabError, match="locked"):
        e2e.go(env, c, "holdout")
    assert opened == [] and store.read_leaderboard(env["lb"]) == []
    dev = e2e.go(env, c, "dev")
    assert {kind for _, _, kind in opened} == {"entry_detail", "refused_planned_reward"}
    assert all(set_name == "dev" for set_name, _, _ in opened)
    if not dev["passed"]:
        with pytest.raises(store.LabError, match="locked"):
            e2e.go(env, c, "holdout")
        assert all(set_name == "dev" for set_name, _, _ in opened)
    assert not os.path.exists(os.path.join(env["out"], e2e.key12(env, dev) + "_holdout_detail.json"))


def test_a_companion_is_never_loaded_for_a_set_without_a_registered_version(env):
    config = json.load(open(env["cfg"]))
    with pytest.raises(store.LabError, match="needs a registered set version"):
        store.load_companion(env["data"], "dev", config, "entry_detail", "0" * 64, env["reg"])
    with pytest.raises(store.LabError, match="unknown companion"):
        store.load_companion(env["data"], "dev", config, "anything", "0" * 64, env["reg"])


# ------------------------------------------------------------------ cross-checks against the live code


def _live():
    """The backend on the path (the lab's own runs never need it). Skipped where it is absent."""
    for sub in ("src", ""):
        path = os.path.join(REPO, "backend", sub)
        if path not in sys.path:
            sys.path.append(path)
    return pytest.importorskip("app.services.planned_reward_risk")


def test_the_planned_reward_check_is_the_live_one_at_the_lines_the_build_cites():
    """backend/src/app/services/planned_reward_risk.py: line 56 (worst zone edge), 81-96 (risk and
    size-weighted reward, the runner zero), 115 (reward >= risk); called at
    governed_blofin_demo.py:1695 and canonical_trade_plan.py:282."""
    live = _live()
    from copy import deepcopy
    from decimal import Decimal

    from app.schemas.trade_plan import TradePlanRevisionCreate
    from tests.support.phase7_trade_plan import make_world, plan_terms

    for rel, line, text in (
            ("services/planned_reward_risk.py", 56, "entry = terms.entry_zone.upper if long else terms.entry_zone.lower"),
            ("services/planned_reward_risk.py", 96, "reward += distance * fraction"),
            ("services/planned_reward_risk.py", 115, "meets_minimum=reward >= risk * MINIMUM_REWARD_RISK"),
            ("services/governed_blofin_demo.py", 1695, "planned_reward_risk(revised)"),
            ("services/canonical_trade_plan.py", 282, "planned_reward_risk(command.terms)"),
            ("services/automated_paper_loop.py", 515, "planned_reward_risk(terms)"),
            ("services/automated_paper_loop.py", 1646, "def first_level_ladder_legs("),
            ("services/automated_paper_loop.py", 1604, "def htf_swing_levels("),
            ("strategy_brain/detector.py", 151, "extreme = highs[impulse]"),
            ("strategy_brain/detector.py", 197, "and closes[i] > extreme"),
            ("strategy_brain/detector.py", 214, "entry = closes[i] * sign if confirmed == i else extreme * sign"),
            ("strategy_brain/detector.py", 217, "target = (extreme + span) * sign"),
            ("strategy_brain/dline/live.py", 84, "tp1_distance_fraction: Decimal"),
            ("strategy_brain/dline/live.py", 331, "entry = closes[i]"),
            ("strategy_brain/dline/live.py", 365, "level = toward_entry(line.breakout_level)"),
            ("strategy_brain/dline/live.py", 391, "retest_limit=level"),
            ("strategy_brain/dline/live.py", 504, "breakout_level=at(i)"),
            ("strategy_brain/dline/live.py", 505, "structure_extreme=highs[a]"),
            ("strategy_brain/dline/live.py", 555, "price = min(bar.open, limit) if long else max(bar.open, limit)")):
        with open(os.path.join(REPO, "backend", "src", "app", rel)) as handle:
            assert text in handle.readlines()[line - 1], f"{rel}:{line} moved; update the citations"
    template = plan_terms(make_world().candidate).model_dump(mode="python")

    def terms(sign, entry, stop, ladder):
        p = deepcopy(template)
        p["side"] = "BUY" if sign > 0 else "SELL"
        p["entry_zone"].update(lower=Decimal(str(entry)) * Decimal("0.999"), upper=Decimal(str(entry)) * Decimal("1.001"))
        exits = p["risk_and_exits"]
        exits["stop"]["value"] = Decimal(str(stop))
        leg = exits["targets"][0]
        exits["targets"] = [{**deepcopy(leg), "order": i + 1, "price": {"value": Decimal(str(price)), "unit": "USDT"},
                             "quantity_fraction": Decimal(str(f))} for i, (price, f) in enumerate(ladder)]
        runner_share = Decimal(1) - sum(Decimal(str(f)) for _, f in ladder)
        exits["runner"].update(enabled=True, remaining_quantity_fraction=runner_share,
                               activation_target_order=len(ladder))
        return TradePlanRevisionCreate.model_validate(p)

    seen = set()
    for sign in (1, -1):
        for levels in ([101.7, 103.0, 104.0], [102.0, 105.0, 107.0], [101.7, 101.9, 102.0], [101.7],
                       [103.0, 103.1], [101.6, 104.3], [102.5, 102.9, 103.4], [101.9, 102.6, 108.0]):
            mirrored = [100.0 + sign * (p - 100.0) for p in levels]
            t = nested_trade(mirrored, stop=100.0 - sign * 2.0, brk=100.0 - sign * 0.5)
            for ladder in (t["ladder"], replay.rebuilt_ladder(t, 100.0, skip_first=True),
                           replay.rebuilt_ladder(t, 100.0, min_gap_r=0.3)):
                if isinstance(ladder, str):
                    continue
                lab = live_checks(sign, 100.0, t["stop"], ladder)
                assert lab in (None, "reward_below_risk")
                measured = live.measure_planned_reward_risk(terms(sign, 100.0, t["stop"], ladder))
                assert measured.meets_minimum == (lab is None), (sign, levels, ladder)
                seen.add(lab)
    assert seen == {None, "reward_below_risk"}  # both sides of the check were exercised


def test_the_stored_ladder_levels_are_the_ones_the_live_first_level_ladder_uses():
    _live()
    from decimal import Decimal

    from app.services.automated_paper_loop import first_level_ladder_legs

    for sign in (1, -1):
        for levels in ([102.0, 105.0, 101.2, 107.0], [101.7, 103.0, 104.0], [101.0], [104.5, 102.2]):
            mirrored = [100.0 + sign * (p - 100.0) for p in levels]
            t = nested_trade(mirrored, stop=100.0 - sign * 2.0, brk=100.0 - sign * 0.5)
            legs, _ = first_level_ladder_legs(
                is_long=sign > 0, entry=Decimal("100"), stop=Decimal(str(t["stop"])),
                measured_move=Decimal(str(mirrored[0])), htf_levels=[Decimal(str(p)) for p in mirrored[1:]],
                tp1_r=Decimal("0.75"))
            assert [(float(p), float(f)) for p, f, _ in legs] == [
                (pytest.approx(price, abs=1e-9), f) for price, f in t["ladder"]]


def test_the_break_level_and_confirmation_close_come_from_the_nested_detector():
    """entry_detail.py against ``detect_nested`` (detector.py lines 151, 197, 214) on the backend's
    own Nested fixture: the level is the impulse extreme, the close is beyond it, and a signal
    that no longer matches its stored row stops the run."""
    _live()
    live_tests = pytest.importorskip("tests.test_strategy_brain_nested")
    from decimal import Decimal

    from app.schemas.nested_continuation import BrainSetupState, NestedContinuationSpec, NestedParameters
    from app.strategy_brain.detector import detect_nested

    import entry_detail

    tick, checked = Decimal("0.1"), 0
    for bearish in (False, True):
        series = live_tests.bars(bearish=bearish)
        direction = "short" if bearish else "long"
        spec = NestedContinuationSpec(symbol="BTCUSDT", direction=direction, trigger_timeframe=series[0].timeframe,
                                      parameters=NestedParameters(**entry_detail.NESTED_PARAMS))
        for end in range(8, len(series) + 1):
            window = series[:end]
            events = detect_nested(window, spec, evaluated_at=window[-1].interval_end)
            e = events[-1] if events else None
            if e is None or e.state is not BrainSetupState.CONFIRMED or e.confirmed_index != end - 1:
                continue
            row = {"symbol": "BTCUSDT", "timeframe": "15m", "direction": direction, "stage": e.stage,
                   "detected_at": window[-1].interval_end.isoformat(),
                   "stop": str(entry_detail._round(e.stop, tick, up=bearish)),
                   "target": str(entry_detail._round(e.targets[0], tick, up=bearish))}
            got = entry_detail.nested_detail(window, row, tick)
            impulse, sign = window[e.impulse_index], -1 if bearish else 1
            level = impulse.low if bearish else impulse.high
            assert Decimal(got["break_level"]) == level and Decimal(got["confirm_close"]) == window[-1].close
            assert (window[-1].close - level) * sign > 0 and (level - e.stop) * sign > 0
            assert Decimal(e.quality_components["distance_from_structure"]) == abs(window[-1].close - level)
            assert Decimal(got["measured_move"]) == e.targets[0]
            with pytest.raises(entry_detail.DetailError, match="differs from the stored row"):
                entry_detail.nested_detail(window, {**row, "stop": str(Decimal(row["stop"]) + tick)}, tick)
            with pytest.raises(entry_detail.DetailError, match="no confirmed Nested signal"):
                entry_detail.nested_detail(window[:-1], row, tick)
            checked += 1
    assert checked >= 2
