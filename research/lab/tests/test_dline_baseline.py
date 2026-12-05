"""Config version 2 (PREREG_dline_baseline_retest_2026-12-05.md): the D-line baseline is the live
one. No stop move after TP1 or TP2; the 15% runner trails 5 closed candles after the last target.
The trade sets still store ``be: true`` on D-line trades; ``config.json`` ``baseline_rules``
overrides it. Earlier leaderboard rows and result files stay as they were.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

import export_web
import pytest
import replay
import run as runner
import schema
import store
from conftest import LAB, MIN, T0
from test_stop_after_tp1 import BE, LADDER, LONG, flat_rows, market, row, tp1_then

RULES = {"_comment": "x", "nested": {"be_after_tp1": False}, "dline": {"be_after_tp1": False}}
BASE = runner.BASELINE


def trade(family="dline", be=True, ladder=LADDER):
    return {"id": "t", "family": family, "symbol": "BTCUSDT", "tf": "15m", "sign": LONG,
            "signal_ms": T0, "entry_ms": T0, "entry": 100.0, "stop": 99.0,
            "ladder": [list(x) for x in ladder], "be": be, "trail": 5}


def test_the_committed_config_is_version_2_with_dline_break_even_off():
    config, _ = store.load_config(os.path.join(LAB, "config.json"))
    assert config["version"] >= 2  # version 3 changed the sets only (test_trade_set_v2.py)
    assert config["baseline_rules"]["dline"] == {"be_after_tp1": False}
    assert config["baseline_rules"]["nested"] == {"be_after_tp1": False}
    assert "no stop move after any target" in config["baseline"]["dline"]
    # everything the pass rule and the sets depend on is as before
    assert config["primary_slippage_bps"] == 3 and config["slippage_bps"] == [0, 3, 5]
    assert config["pass_rule"]["dev"] == {"min_diff_r_per_trade": 0.05, "ci_low_must_exceed_zero": False,
                                          "min_periods_better": 2}
    assert config["pass_rule"]["holdout"] == {"min_diff_r_per_trade": 0.05, "ci_low_must_exceed_zero": True,
                                              "min_periods_better": 3}


def test_baseline_stop_mode_follows_the_rules_then_the_stored_flag():
    assert replay.baseline_stop_mode(trade(be=True)) == "be_after_tp1"  # config version 1
    assert replay.baseline_stop_mode(trade(be=True), RULES) == "none"
    assert replay.baseline_stop_mode(trade(be=True), {"dline": {"be_after_tp1": True}}) == "be_after_tp1"
    assert replay.baseline_stop_mode(trade("nested", be=False), RULES) == "none"
    assert replay.baseline_stop_mode(trade("live", be=True), RULES) == "be_after_tp1"  # not listed
    assert replay.baseline_stop_mode(trade(be=True), {"dline": {}}) == "be_after_tp1"


def test_dline_baseline_does_not_move_the_stop_after_tp1():
    # TP1 fills at minute 3, price falls back through the entry to 99.2, later to 98
    rows = tp1_then(0, drop_minute=40, drop_low=99.2)
    rows[41:] = [row(99.2, 99.2, 99.2, 99.2)] * (len(rows) - 41)
    rows[60] = row(99.2, 99.2, 98.0, 98.0)
    new = replay.replay_trade(trade(), BASE, market(rows), 0.0, RULES)
    old = replay.replay_trade(trade(), BASE, market(rows), 0.0)
    assert [f[2] for f in old["fills"]] == [101.0, pytest.approx(BE)]  # old: out at break-even
    assert old["fills"][-1][0] == T0 + 41 * MIN and old["r"] > 0
    assert [f[2] for f in new["fills"]] == [101.0, 99.0]  # live: the original stop, 20 minutes later
    assert new["fills"][-1][0] == T0 + 61 * MIN and new["fills"][-1][3] is True
    assert new["hits"] == 1 and new["r"] < 0  # a TP1 trade can end net negative again
    assert new["r"] == pytest.approx(0.15 * 1.0 - 0.85 * 1.0 - (100 + 0.15 * 101 + 0.85 * 99) * replay.TAKER)


def test_dline_baseline_keeps_the_trade_alive_where_break_even_closed_it():
    # the same dip under the entry, then TP2 and TP3: break-even missed them, live does not
    rows = tp1_then(0, drop_minute=40, drop_low=99.2)
    rows[80] = row(100.5, 103.5, 100.5, 103.2)
    rows[81:] = [row(103.2, 103.2, 103.2, 103.2)] * (len(rows) - 81)
    new = replay.replay_trade(trade(), BASE, market(rows), 0.0, RULES)
    old = replay.replay_trade(trade(), BASE, market(rows), 0.0)
    assert old["hits"] == 1 and new["hits"] == 3 and new["r"] > old["r"]


def test_dline_baseline_does_not_move_the_stop_after_tp2_either():
    rows = flat_rows(3) + [row(100.0, 102.5, 100.0, 100.5)] + flat_rows(396, 100.5)  # TP1 and TP2
    rows[40] = row(100.5, 100.5, 99.2, 99.2)
    rows[41:] = [row(99.2, 99.2, 99.2, 99.2)] * (len(rows) - 41)
    rows[60] = row(99.2, 99.2, 98.0, 98.0)
    new = replay.replay_trade(trade(), BASE, market(rows), 0.0, RULES)
    assert [f[2] for f in new["fills"]] == [101.0, 102.0, 99.0] and new["hits"] == 2
    assert [round(f[1], 2) for f in new["fills"]] == [0.15, 0.5, 0.35]  # TP3 leg and runner at the stop


def test_dline_runner_trails_five_closed_candles_after_the_last_target():
    # all three targets fill at minute 3; the fixture's closed 15m candles have their low at 100
    rows = flat_rows(3) + [row(100.0, 103.5, 100.0, 103.2)] + flat_rows(396, 103.2)
    rows[40] = row(103.2, 103.2, 99.5, 99.5)
    res = replay.replay_trade(trade(), BASE, market(rows), 0.0, RULES)
    assert res["hits"] == 3 and [round(f[1], 2) for f in res["fills"]] == [0.15, 0.5, 0.2, 0.15]
    assert res["fills"][-1][2] == 100.0 and res["fills"][-1][3] is True  # the trail, not the first stop
    old = replay.replay_trade(trade(), BASE, market(rows), 0.0)  # config version 1: break-even is tighter
    assert old["fills"][-1][2] == pytest.approx(BE)
    two = replay.replay_trade(trade(ladder=[(101.0, 0.15), (102.0, 0.7)]), BASE, market(rows), 0.0, RULES)
    assert [round(f[1], 2) for f in two["fills"]] == [0.15, 0.7, 0.15] and two["fills"][-1][2] == 100.0


def test_nested_baseline_is_unchanged_by_the_rules():
    rows = tp1_then(0, drop_minute=40)
    for rows_ in (rows, flat_rows(3) + [row(100.0, 103.5, 100.0, 103.2)] + flat_rows(396, 103.2)):
        a = replay.replay_trade(trade("nested", be=False), BASE, market(rows_), 3.0, RULES)
        b = replay.replay_trade(trade("nested", be=False), BASE, market(rows_), 3.0)
        assert a == b


def test_variants_that_name_their_stop_ignore_the_rules_and_v5_follows_them():
    rows = tp1_then(0, drop_minute=40)
    for mode in ("minus_half_r_after_tp1", "be_after_tp1", "be_after_tp2", "be_on_close_beyond_tp1", "none"):
        c = schema.normalize({"id": "v", "hypothesis": "stop after tp1 test", "stop": {"mode": mode}})
        assert replay.replay_trade(trade(), c, market(rows), 0.0, RULES) == \
            replay.replay_trade(trade(), c, market(rows), 0.0)
    v5 = schema.normalize({"id": "v", "hypothesis": "stop after tp1 test", "stop": {"mode": "tp2_time_exit"}})
    assert replay.replay_trade(trade(), v5, market(rows), 0.0)["fills"][-1][2] == pytest.approx(BE)
    assert replay.replay_trade(trade(), v5, market(rows), 0.0, RULES)["fills"][-1][2] == 99.0


def test_result_files_are_keyed_by_candidate_and_config_from_version_2():
    h, sha_a, sha_b = "ab" * 32, "1" * 64, "2" * 64
    assert store.result_stem(h, "dev", {"version": 1}, sha_a) == "abababababab_dev"
    assert store.result_stem(h, "dev", {}, sha_a) == "abababababab_dev"
    a, b = store.result_stem(h, "dev", {"version": 2}, sha_a), store.result_stem(h, "dev", {"version": 2}, sha_b)
    assert a != b and "abababababab" not in a + b  # another config never overwrites
    assert re.fullmatch(r"[0-9a-f]{12}_dev", a) and export_web.RUN_FILE_RE.match(a + ".json")
    row = {"candidate_hash": h, "config_sha12": sha_a[:12], "set": "dev"}
    assert export_web.result_names(row) == [a + ".json", "abababababab_dev.json"]
    assert a[:12] == hashlib.sha256(f"{h}:{sha_a[:12]}".encode()).hexdigest()[:12]


def test_rows_and_results_logged_under_config_version_1_are_untouched():
    with open(os.path.join(LAB, "leaderboard.csv"), "rb") as handle:
        first = b"".join(handle.readlines()[:27])  # the header and the 26 rows up to 2026-12-05T06:49:45Z
    assert hashlib.sha256(first).hexdigest() == "bafb5a05036ceb3147ace7f892ad7217765a19b27f9faea227e0e74f67fb0efa"
    rows = store.read_leaderboard(os.path.join(LAB, "leaderboard.csv"))
    assert {r["config_sha12"] for r in rows[:26]} == {"841c1e7f54cd"}
    for r in rows[:26]:  # their result files still describe the run under the old config
        path = os.path.join(LAB, "results", f"{r['candidate_hash'][:12]}_dev.json")
        with open(path) as handle:
            assert json.load(handle)["config_sha256"].startswith("841c1e7f54cd")
