"""Trade set version 2 (PREREG_trade_set_v2_2026-12-05.md): the live entry rules in the build,
the set register, and the version labels of the web export. The version 1 record stays as it was.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os

import numpy as np
import pytest
from conftest import HOUR, MIN, T0, flat_bars, flat_rows, make_market

import build_trades
import export_web
import store

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
H4 = 4 * HOUR
RULES = json.load(open(os.path.join(LAB, "config.json")))["trade_set_rules"]


def bars_4h(closes):
    n = len(closes)
    c = np.array(closes, dtype=float)
    return {"t": T0 + np.arange(n, dtype=np.int64) * H4, "o": c.copy(), "h": c.copy(), "l": c.copy(), "c": c}


def reference_trend(closes):  # backend services/nested_htf_trend.htf_trend, copied as the oracle
    if len(closes) < 51:
        return 0
    ema = closes[0]
    for close in closes:
        ema = ema + (2.0 / 51) * (close - ema)
    return 1 if closes[-1] > ema else -1


def test_the_4h_trend_reads_only_closed_candles_and_at_most_150_of_them():
    closes = [100.0] * 60 + [float(100 + i) for i in range(1, 200)]
    h4 = bars_4h(closes)
    for k in (150, 151, 200, 259):
        ms = T0 + k * H4  # the first k candles are closed at ms
        assert build_trades.trend_4h_live(h4, ms) == reference_trend(closes[k - 150:k]) == 1
        assert build_trades.trend_4h_live(h4, ms + H4 - MIN) == build_trades.trend_4h_live(h4, ms)
    # live asks for at least 150 closed 4h candles; with fewer the trend is unknown (no trade)
    for k in (40, 51, 120, 149):
        assert reference_trend(closes[:k]) != 0 or k < 51
        assert build_trades.trend_4h_live(h4, T0 + k * H4) == 0
    falling = bars_4h([float(300 - i) for i in range(200)])
    assert build_trades.trend_4h_live(falling, T0 + 200 * H4) == -1
    assert build_trades.trend_4h_live(falling, T0 + 149 * H4) == 0
    assert build_trades.trend_4h_live(falling, T0 + 149 * H4, need_full_read=False) == -1  # not the live rule


def test_htf_swings_come_from_the_256_trigger_candles_grouped_four_at_a_time():
    n = 400
    b = flat_bars("1h", n)  # T0 is on a 4h boundary
    b["h"][:], b["l"][:] = 101.0, 99.0
    b["h"][378] = 110.0  # inside the last 256 candles
    b["h"][50] = 130.0  # older than the window: the bot never reads it
    b["l"][370] = 90.0
    ms = int(b["t"][-1]) + HOUR
    assert build_trades.htf_levels_live(b, "1h", ms, 1) == [110.0]
    assert build_trades.htf_levels_live(b, "1h", ms, -1) == [90.0]
    assert build_trades.htf_levels_live(b, "1h", ms, 1, window=400) == [130.0, 110.0]
    # a swing needs two closed higher candles after it: the newest groups cannot be one yet
    b["h"][395] = 150.0
    assert build_trades.htf_levels_live(b, "1h", ms, 1) == [110.0]
    # a missing candle breaks its group, which is dropped
    gap = {k: np.delete(v, 377) for k, v in b.items()}
    assert build_trades.htf_levels_live(gap, "1h", ms, 1) == []


def market(sym_price=100.0, n=800, trend=1):
    mk = make_market(flat_rows(n * 60, sym_price), n_bars=n, price=sym_price)
    mk.bars["15m"], mk.bars["30m"] = flat_bars("15m", 4 * n, sym_price), flat_bars("30m", 2 * n, sym_price)
    mk.bars["4h"] = flat_bars("4h", 200, sym_price)
    closes = [sym_price - trend * 20 + trend * 0.1 * i for i in range(200)]
    mk.bars["4h"]["c"] = np.array(closes)
    return mk


AT = T0 + 700 * HOUR  # 175 closed 4h candles: the trend is known


def nested_row(tf="15m", direction="long", stage="N2", at=AT):
    from datetime import UTC, datetime
    sign = 1 if direction == "long" else -1
    return {"family": "nested", "symbol": "BTCUSDT", "timeframe": tf, "direction": direction,
            "detected_at": datetime.fromtimestamp(at / 1000, UTC).isoformat(), "stage": stage,
            "stop": str(100 - sign * 1.0), "target": str(100 + sign * 3.0)}


def dline_row(stop, direction="long", at=AT):
    from datetime import UTC, datetime
    sign = 1 if direction == "long" else -1
    risk = abs(100 - stop)
    return {"family": "dline", "symbol": "BTCUSDT", "timeframe": "1h", "direction": direction,
            "detected_at": datetime.fromtimestamp(at / 1000, UTC).isoformat(), "stop": str(stop),
            "targets": [[str(100 + sign * 1.5 * risk), "0.15"], [str(100 + sign * 3 * risk), "0.5"],
                        [str(100 + sign * 4 * risk), "0.2"]], "runner_fraction": "0.15"}


def test_nested_15m_trades_only_with_the_4h_trend_and_other_timeframes_are_not_filtered():
    up = market(trend=1)
    assert build_trades.build_one_reason(nested_row("15m", "long"), up, RULES)[1] is None
    assert build_trades.build_one_reason(nested_row("15m", "short"), up, RULES) == (None, "nested_against_4h_trend")
    assert build_trades.build_one_reason(nested_row("30m", "short"), up, RULES)[1] is None
    assert build_trades.build_one_reason(nested_row("1h", "short"), up, RULES)[1] is None
    assert build_trades.build_one_reason(nested_row("15m", "short"), up, None)[1] is None  # the v1 build
    early = nested_row("15m", "long", at=T0 + 596 * HOUR)  # 149 closed 4h candles: unknown, as live
    assert build_trades.build_one_reason(early, up, RULES) == (None, "nested_against_4h_trend")
    assert build_trades.build_one_reason(nested_row("15m", "long", at=T0 + 600 * HOUR), up, RULES)[1] is None
    assert build_trades.build_one_reason(nested_row("30m", "long", at=T0 + 596 * HOUR), up, RULES)[1] is None
    assert build_trades.build_one_reason(nested_row(stage="N1"), up, RULES) == (None, "nested_stage_below_minimum")


def test_dline_stops_closer_than_one_and_a_half_percent_are_refused():
    mk = market()
    assert build_trades.build_one_reason(dline_row(98.6), mk, RULES) == (None, "dline_stop_too_close_for_fees")
    assert build_trades.build_one_reason(dline_row(101.4, "short"), mk, RULES) == (None, "dline_stop_too_close_for_fees")
    for stop, direction in ((98.5, "long"), (98.0, "long"), (101.5, "short")):  # exactly 1.5% is allowed
        trade, reason = build_trades.build_one_reason(dline_row(stop, direction), mk, RULES)
        assert reason is None and trade["family"] == "dline"
    assert build_trades.build_one_reason(dline_row(98.6), mk, None)[1] is None  # the v1 build
    assert build_trades.build_one(dline_row(98.6), mk, RULES) is None


def test_the_committed_config_is_version_3_and_only_the_sets_changed():
    config, sha = store.load_config(os.path.join(LAB, "config.json"))
    assert config["version"] == 3
    assert config["sets"]["dev"]["file"] == "dev_v2.json" and config["sets"]["dev"]["set_version"] == 2
    assert config["sets"]["holdout"]["file"] == "holdout_v2.json" and config["sets"]["holdout"]["locked"] is True
    assert config["trade_set_rules"] == {
        "_comment": config["trade_set_rules"]["_comment"], "version": 2, "one_position_per": "coin",
        "nested": {"timeframes": ["15m", "30m", "1h"], "stages": ["N2", "N3", "N4_PLUS"],
                   "trend_4h_timeframes": ["15m"], "trend_4h_read_bars": 150,
                   "trend_4h_unknown_below_read_bars": True,
                   "htf_swing_trigger_candles": 256},
        "dline": {"timeframes": ["1h"], "min_reward_risk_tp2": 2, "min_stop_distance_percent": 1.5}}
    assert config["baseline_rules"]["dline"] == {"be_after_tp1": False}
    assert [p["name"] for p in config["sets"]["dev"]["periods"]] == ["2023-11..2024-10", "2024-11..2025-10", "live-demo"]
    assert [p["from"] for p in config["sets"]["holdout"]["periods"]] == ["2020-01-01", "2021-01-01", "2022-01-01", "2023-01-01"]
    register = json.load(open(os.path.join(LAB, "trade_sets.json")))
    assert register["configs"][sha[:12]] == {"config_version": 3, "baseline_version": 2, "set_version": 2,
                                              "since": "2026-12-05"}
    assert register["current_set_version"] == 2 and register["current_config"] == sha[:12]
    store.check_config_registered(sha)
    with pytest.raises(store.LabError, match="not the registered current config"):
        store.check_config_registered("21aa7b93c4b2" + "0" * 52)  # an earlier config no longer runs


def test_the_register_holds_both_set_versions_and_no_outcome():
    v1 = store.registered_set(1, "dev")
    assert v1["sha256"].startswith("ef7c37ad19a1") and v1["trades"] == 1128
    assert store.registered_set(1, "holdout") is None  # a version 1 holdout was never built
    for name in ("dev", "holdout"):
        entry = store.registered_set(2, name)
        assert len(entry["sha256"]) == 64 and not entry["sha256"].startswith("ef7c37ad19a1")
        assert entry["trades"] == sum(entry["family"].values()) == sum(entry["coin"].values())
        assert entry["trades"] == sum(entry["period"].values()) == sum(entry["timeframe"].values())
        assert set(entry["family_timeframe"]) <= {"nested 15m", "nested 30m", "nested 1h", "dline 1h"}
    text = open(os.path.join(LAB, "trade_sets.json")).read()
    for word in ("recorded_r", "net_r", "win_rate", "r_per_"):  # counts only, holdout included
        assert word not in text
    assert store.registered_set(9, "dev") is None


def _data(tmp_path, name, trades):
    folder = tmp_path / "trades"
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(trades))
    (folder / "manifest.json").write_text(json.dumps({name: store.sha256_file(str(path))}))
    return str(tmp_path), store.sha256_file(str(path))


def test_the_runner_refuses_a_set_that_is_not_the_registered_one(tmp_path):
    config = {"sets": {"dev": {"file": "dev_v2.json", "set_version": 2}}}
    data, sha = _data(tmp_path, "dev_v2.json", [{"id": "x"}])
    register = tmp_path / "trade_sets.json"

    def write(sets):
        register.write_text(json.dumps({"versions": [{"set_version": 2, "sets": sets}]}))

    write({"dev": {"sha256": sha}})
    assert store.load_trade_set(data, "dev", config, str(register))[1] == sha
    write({"dev": {"sha256": "0" * 64}})
    with pytest.raises(store.LabError, match="not the registered set version 2"):
        store.load_trade_set(data, "dev", config, str(register))
    write({"dev": None})
    with pytest.raises(store.LabError, match="no fingerprint"):
        store.load_trade_set(data, "dev", config, str(register))
    # the version 1 set under the version 3 config is refused too (the committed register)
    v3 = copy.deepcopy(config)
    with pytest.raises(store.LabError, match="not the registered"):
        store.load_trade_set(data, "dev", v3)
    # a config without set_version (versions 1 and 2) keeps the manifest check only
    assert store.load_trade_set(data, "dev", {"sets": {"dev": {"file": "dev_v2.json"}}})[1] == sha


def test_rows_and_results_logged_on_the_version_1_set_are_untouched():
    with open(os.path.join(LAB, "leaderboard.csv"), "rb") as handle:
        first = b"".join(handle.readlines()[:32])  # the header and the 31 rows on set ef7c37ad19a1
    assert hashlib.sha256(first).hexdigest() == V1_ROWS_SHA256
    rows = store.read_leaderboard(os.path.join(LAB, "leaderboard.csv"))
    assert {r["set_sha12"] for r in rows[:31]} == {"ef7c37ad19a1"}
    assert {r["config_sha12"] for r in rows[:31]} == {"841c1e7f54cd", "21aa7b93c4b2"}
    new = rows[31:]
    assert new and all(r["set_sha12"] != "ef7c37ad19a1" for r in new)
    check_rows_after_v1(new)
    with open(os.path.join(LAB, "results", "V1_RECORD.sha256")) as handle:
        record = [line.split() for line in handle if line.strip()]
    assert len(record) == 105  # every result file that existed before the version 2 sets
    for digest, name in record:  # same check as: cd results && sha256sum -c V1_RECORD.sha256
        assert store.sha256_file(os.path.join(LAB, "results", name)) == digest, name


def check_rows_after_v1(new: list[dict]) -> None:
    """What stays true of the rows after the version 1 record, also after real holdout runs."""
    dev_sha, holdout_sha = (store.registered_set(2, name)["sha256"][:12] for name in ("dev", "holdout"))
    dev = [r for r in new if r["set"] == "dev"]
    holdout = [r for r in new if r["set"] == "holdout"]
    assert len(dev) + len(holdout) == len(new)
    assert {r["set_sha12"] for r in dev} <= {dev_sha}
    assert {r["set_sha12"] for r in holdout} <= {holdout_sha}
    hashes = [r["candidate_hash"] for r in holdout]
    assert len(hashes) == len(set(hashes))  # one holdout run per candidate
    for i, r in enumerate(new):
        if r["set"] == "holdout":  # an earlier passing dev row of the same candidate and config
            assert any(d["set"] == "dev" and d["passed"] == "1" and d["candidate_hash"] == r["candidate_hash"]
                       and d["config_sha12"] == r["config_sha12"] for d in new[:i]), r["candidate_id"]


def test_the_row_checks_accept_a_legitimate_holdout_run_and_reject_the_others(tmp_path):
    dev_sha, holdout_sha = (store.registered_set(2, name)["sha256"][:12] for name in ("dev", "holdout"))
    lb = str(tmp_path / "leaderboard.csv")

    def row(set_name, passed, cand="a" * 64, config="c" * 12):
        return {"candidate_id": "x", "candidate_hash": cand, "set": set_name, "passed": passed,
                "set_sha12": dev_sha if set_name == "dev" else holdout_sha, "config_sha12": config,
                "slippage_bps": 3}

    for r in (row("dev", 0, cand="b" * 64), row("dev", 1), row("holdout", 0)):  # a dev pass, then its one holdout run
        store.append_leaderboard(lb, r)
    good = store.read_leaderboard(lb)
    check_rows_after_v1(good)
    store.check_holdout_allowed(good[:2], "a" * 64, "c" * 64)  # the lock allowed exactly that run
    bad = {
        "a second holdout run of the candidate": [*good, good[2]],
        "a holdout run without a dev pass": [good[0], {**good[2], "candidate_hash": "b" * 64}],
        "a dev pass under another config": [{**good[1], "config_sha12": "d" * 12}, good[2]],
        "a holdout run before the dev pass": [good[2], good[1]],
        "a holdout row on another set": [good[1], {**good[2], "set_sha12": "0" * 12}],
        "a dev row on the version 1 set": [{**good[1], "set_sha12": "ef7c37ad19a1"}],
    }
    for why, rows in bad.items():
        with pytest.raises(AssertionError):
            check_rows_after_v1(rows)
        assert why


def test_the_web_export_labels_every_run_with_its_set_and_baseline():
    data = export_web.build()
    assert data["current"] == {"setVersion": 2, "baselineVersion": 2}
    rows = store.read_leaderboard(os.path.join(LAB, "leaderboard.csv"))
    by_key = {run["key"]: run for run in data["runs"]}
    for index, row in enumerate(rows):
        run = by_key[f"{index}:{row['candidate_id']}:{row['set']}"]
        want = {"841c1e7f54cd": (1, 1), "21aa7b93c4b2": (1, 2)}.get(row["config_sha12"], (2, 2))
        assert (run["setVersion"], run["baselineVersion"]) == want
    assert export_web.render(data) == export_web.render(export_web.build())  # deterministic
    with pytest.raises(ValueError, match="not registered"):
        export_web.row_versions(export_web.config_versions(LAB), {"config_sha12": "f" * 12})


V1_ROWS_SHA256 = "1cab0d223002464b450c122c90c98839f3d0de6c62a74d5de0e9a7dbbf3541b7"
