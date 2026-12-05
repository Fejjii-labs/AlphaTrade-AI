"""End to end on a synthetic CSV market: runner, leaderboard logging, holdout lock, set integrity."""

from __future__ import annotations

import copy
import csv
import json
import os
import subprocess
import sys
from datetime import UTC, datetime

import numpy as np
import pytest
import run as runner
import store

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MIN, DAY = 60_000, 86_400_000
D0 = int(datetime(2023, 11, 15, tzinfo=UTC).timestamp() * 1000)
DAYS = 26
SYM = "BTCUSDT"
HYP = "skip the short trades because the fixture market only rises"


def write_klines(folder, interval, step_min, t, o, h, low, c):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{SYM}-{interval}-2023-11.csv"), "w", newline="") as handle:
        w = csv.writer(handle)
        for i in range(len(t)):
            w.writerow([int(t[i]), o[i], h[i], low[i], c[i], 1.0, 0, 0, 0, 0, 0, 0])


def make_data(root):
    n = DAYS * 1440
    t = D0 + np.arange(n, dtype=np.int64) * MIN
    c = 100.0 * (1 + 0.00005 * np.arange(n))  # a steady rise: longs win, shorts hit their stop
    o = np.concatenate(([c[0]], c[:-1]))
    h, low = np.maximum(o, c) * 1.00002, np.minimum(o, c) * 0.99998
    write_klines(os.path.join(root, "klines1m"), "1m", 1, t, o, h, low, c)
    for interval, k in (("15m", 15), ("30m", 30), ("1h", 60), ("2h", 120), ("4h", 240)):
        m = n // k
        sl = lambda a, m=m, k=k: a[: m * k].reshape(m, k)  # noqa: E731
        write_klines(os.path.join(root, "klines"), interval, k, t[: m * k : k], sl(o)[:, 0],
                     sl(h).max(1), sl(low).min(1), sl(c)[:, -1])


def make_trades(per_period=8):
    trades = []
    for p, start_day in enumerate((2, 12)):
        for i in range(per_period * 2):
            ms = D0 + (start_day + i * 0.5) * DAY
            ms = int(ms // (4 * 60 * MIN) * (4 * 60 * MIN))
            minute = (ms - D0) // MIN
            price = 100.0 * (1 + 0.00005 * minute)
            sign = 1 if i % 2 == 0 else -1
            trades.append({
                "id": f"t{p}-{i}", "source": "hist", "family": "nested", "symbol": SYM, "tf": "1h",
                "sign": sign, "signal_ms": ms, "entry_ms": ms, "entry": price,
                "stop": price * (1 - sign * 0.01),
                "ladder": [[price * (1 + sign * x), f] for x, f in ((0.0075, 0.15), (0.015, 0.5), (0.025, 0.2))],
                "be": False, "trail": 5, "stage": "N2", "recorded_r": {}})
    return trades


@pytest.fixture
def env(tmp_path):
    data = str(tmp_path / "data")
    make_data(data)
    config, _ = store.load_config(os.path.join(LAB, "config.json"))
    config = copy.deepcopy(config)
    for name, windows in (("dev", (("2023-11-16", "2023-11-26"), ("2023-11-26", "2023-12-10"))),
                          ("holdout", (("2023-11-16", "2023-11-26"), ("2023-11-26", "2023-12-10")))):
        config["sets"][name]["periods"] = [
            {"name": f"P{i + 1}", "from": a, "to": b, "source": "hist"} for i, (a, b) in enumerate(windows)]
    config["pass_rule"]["holdout"]["min_periods_better"] = 2
    for name in ("dev", "holdout"):  # synthetic sets: the plain file names, no registered fingerprint
        config["sets"][name]["file"] = f"{name}.json"
        config["sets"][name].pop("set_version", None)
    cfg_path = str(tmp_path / "config.json")
    json.dump(config, open(cfg_path, "w"))
    os.makedirs(os.path.join(data, "trades"))
    manifest = {}
    for name in ("dev.json", "holdout.json"):
        path = os.path.join(data, "trades", name)
        json.dump(make_trades(), open(path, "w"))
        manifest[name] = store.sha256_file(path)
    json.dump(manifest, open(os.path.join(data, "trades", "manifest.json"), "w"))
    env = {"data": data, "cfg": cfg_path, "lb": str(tmp_path / "lb.csv"), "out": str(tmp_path / "out"),
           "tmp": tmp_path, "reg": str(tmp_path / "trade_sets.json")}
    reregister(env)
    return env


def reregister(env):
    """The test's own register names the test config as current (what a maintainer does for real)."""
    json.dump({"current_config": store.load_config(env["cfg"])[1][:12], "versions": [], "configs": {}},
              open(env["reg"], "w"))


def key12(env, res):
    """The 12 hex digits run.py names this run's result files with (store.result_stem)."""
    config, sha = store.load_config(env["cfg"])
    return store.result_stem(res["candidate_hash"], "x", config, sha)[:12]


def write_cand(env, name, **kw):
    path = str(env["tmp"] / f"{name}.json")
    json.dump({"id": name, "hypothesis": HYP, **kw}, open(path, "w"))
    return path


def go(env, cand, set_name):
    return runner.run(cand, set_name, env["data"], config_path=env["cfg"], leaderboard=env["lb"],
                      out_dir=env["out"], quiet=True, register=env["reg"])


def test_baseline_candidate_has_zero_difference_and_is_logged(env):
    res = go(env, write_cand(env, "same"), "dev")
    lvl = res["levels"]["3"]
    assert lvl["diff_per_trade"] == pytest.approx(0, abs=1e-12) and not res["passed"]
    assert lvl["baseline"]["trades"] == 32 and lvl["trade_count_change"] == 0
    rows = store.read_leaderboard(env["lb"])
    assert len(rows) == 1 and rows[0]["set"] == "dev" and rows[0]["candidate_hash"] == res["candidate_hash"]
    assert rows[0]["set_sha12"] and rows[0]["config_sha12"] and rows[0]["timestamp_utc"].endswith("Z")
    stem = os.path.join(env["out"], key12(env, res) + "_dev")
    assert os.path.exists(stem + ".json") and open(stem + ".md").read().startswith("# same on dev")


def test_every_run_is_appended_so_trials_are_countable(env):
    c = write_cand(env, "same")
    go(env, c, "dev")
    go(env, c, "dev")
    go(env, write_cand(env, "other", skip={"directions": ["long"]}), "dev")
    rows = store.read_leaderboard(env["lb"])
    assert len(rows) == 3 and len({r["candidate_hash"] for r in rows}) == 2


def test_skipping_losing_shorts_passes_dev_and_counts_them(env):
    res = go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    lvl = res["levels"]["3"]
    assert res["passed"] and res["periods_better"] == 2
    assert lvl["trade_count_change"] == -16 and lvl["skipped_losers"]["count"] == 16
    assert lvl["skipped_winners"]["count"] == 0 and lvl["baseline"]["win_rate"] > 0.4
    assert lvl["by_period"]["P1"]["trade_count_change"] == -8
    assert store.read_leaderboard(env["lb"])[-1]["passed"] == "1"


def test_holdout_refused_without_a_passing_dev_result_and_nothing_is_logged(env):
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    with pytest.raises(store.LabError, match="locked"):
        go(env, c, "holdout")
    assert store.read_leaderboard(env["lb"]) == []
    go(env, write_cand(env, "same"), "dev")  # a dev run that does not pass does not unlock
    with pytest.raises(store.LabError, match="locked"):
        go(env, write_cand(env, "same"), "holdout")
    assert [r["set"] for r in store.read_leaderboard(env["lb"])] == ["dev"]


def test_holdout_runs_once_after_a_dev_pass_and_the_use_is_recorded(env):
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    go(env, c, "dev")
    res = go(env, c, "holdout")
    assert res["holdout_trials_so_far"] == 1 and res["passed"]
    assert [r["set"] for r in store.read_leaderboard(env["lb"])] == ["dev", "holdout"]
    with pytest.raises(store.LabError, match="already used"):
        go(env, c, "holdout")
    assert len(store.read_leaderboard(env["lb"])) == 2  # the refused attempt added nothing


def test_the_lock_follows_the_candidate_hash_not_its_name(env):
    go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    renamed = write_cand(env, "renamed", skip={"directions": ["short"]})
    assert go(env, renamed, "holdout")["passed"]  # same behaviour, same hash: unlocked
    other = write_cand(env, "different", skip={"directions": ["long"]})
    with pytest.raises(store.LabError, match="locked"):
        go(env, other, "holdout")


def test_a_dev_pass_under_another_config_does_not_unlock(env):
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    go(env, c, "dev")
    cfg = json.load(open(env["cfg"]))
    cfg["pass_rule"]["dev"]["min_diff_r_per_trade"] = 0.051  # the rule changed after the dev pass
    json.dump(cfg, open(env["cfg"], "w"))
    with pytest.raises(store.LabError, match="not the registered current config"):
        go(env, c, "holdout")  # an unregistered config never runs
    reregister(env)  # the owner registers the new config: the old dev pass still does not count
    with pytest.raises(store.LabError, match="locked"):
        go(env, c, "holdout")


def test_edited_trade_set_is_refused(env):
    path = os.path.join(env["data"], "trades", "dev.json")
    trades = json.load(open(path))
    trades[0]["stop"] *= 0.5
    json.dump(trades, open(path, "w"))
    with pytest.raises(store.LabError, match="manifest"):
        go(env, write_cand(env, "same"), "dev")


def test_check_holdout_allowed_unit():
    row = {"set": "dev", "candidate_hash": "h" * 64, "passed": "1", "config_sha12": "c" * 12, "slippage_bps": "3"}
    store.check_holdout_allowed([row], "h" * 64, "c" * 64)
    with pytest.raises(store.LabError):
        store.check_holdout_allowed([{**row, "passed": "0"}], "h" * 64, "c" * 64)
    with pytest.raises(store.LabError):
        store.check_holdout_allowed([row, {**row, "set": "holdout"}], "h" * 64, "c" * 64)
    assert store.holdout_trials([row, {**row, "set": "holdout"}, {**row, "set": "holdout"}]) == 1


def test_pass_rule_thresholds():
    rule = {"min_diff_r_per_trade": 0.05, "ci_low_must_exceed_zero": True, "min_periods_better": 3}
    prim = {"diff_per_trade": 0.06, "diff_ci_low": 0.01}
    per = {y: {"diff_per_trade": d} for y, d in (("2020", 0.1), ("2021", 0.1), ("2022", -0.1), ("2023", 0.1))}
    assert store.evaluate_pass(rule, prim, per, set())[0]
    assert not store.evaluate_pass(rule, {**prim, "diff_per_trade": 0.049}, per, set())[0]
    assert not store.evaluate_pass(rule, {**prim, "diff_ci_low": 0.0}, per, set())[0]
    assert not store.evaluate_pass(rule, prim, {**per, "2021": {"diff_per_trade": -1}}, set())[0]
    assert store.evaluate_pass(rule, prim, {**per, "2021": {"diff_per_trade": -1}, "live": {"diff_per_trade": 1}}, {"live"})[0] is False


def test_cli_works_under_isolated_mode_and_refuses_locked_holdout(env):
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    args = ["--candidate", c, "--data", env["data"], "--leaderboard", env["lb"], "--out", env["out"],
            "--config", env["cfg"]]
    # The command line has no way to name another register; the test calls main() with its own.
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import run; "
            "sys.exit(run.main(sys.argv[3:], register=sys.argv[2]))")
    base = [sys.executable, "-I", "-c", code, LAB, env["reg"], *args]
    locked = subprocess.run([*base, "--set", "holdout"], capture_output=True, text=True)
    assert locked.returncode == 2 and "REFUSED" in locked.stderr and "locked" in locked.stderr
    dev = subprocess.run([*base, "--set", "dev"], capture_output=True, text=True)
    assert dev.returncode == 0 and "# noshort on dev:" in dev.stdout, dev.stderr
    # The real command line with a copied config is refused for every set (the real register).
    for set_name in ("dev", "holdout"):
        plain = subprocess.run([sys.executable, "-I", os.path.join(LAB, "run.py"), *args, "--set", set_name],
                               capture_output=True, text=True)
        assert plain.returncode == 2 and "not the registered current config" in plain.stderr


def test_a_copied_config_cannot_open_the_holdout_or_skip_the_register(env):
    """The bypass of the review (M1): drop the lock and the set version, loosen the dev rule."""
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    cfg = json.load(open(env["cfg"]))
    cfg["sets"]["holdout"].pop("locked", None)
    cfg["pass_rule"]["dev"]["min_diff_r_per_trade"] = -99
    json.dump(cfg, open(env["cfg"], "w"))
    for register in (None, env["reg"]):  # the real register and the (now stale) test register
        for set_name in ("holdout", "dev"):
            with pytest.raises(store.LabError, match="not the registered current config"):
                runner.run(c, set_name, env["data"], config_path=env["cfg"], leaderboard=env["lb"],
                           out_dir=env["out"], quiet=True, register=register)
    assert not os.path.exists(env["lb"])  # nothing was scored or logged


def test_the_real_config_opens_the_holdout_only_with_the_lab_leaderboard(env):
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    forged = env["lb"]  # a leaderboard with a "passing" dev row under the real config
    _, sha = store.load_config(os.path.join(LAB, "config.json"))
    import schema
    store.append_leaderboard(forged, {"candidate_hash": schema.candidate_hash(schema.load_candidate(c)),
                                      "set": "dev", "passed": 1, "config_sha12": sha[:12], "slippage_bps": 3})
    with pytest.raises(store.LabError, match="only run against the lab's own leaderboard"):
        runner.run(c, "holdout", env["data"], leaderboard=forged, out_dir=env["out"], quiet=True)


def test_a_rerun_on_another_trade_set_counts_as_another_dev_trial(env):
    c = write_cand(env, "noshort", skip={"directions": ["short"]})
    first = go(env, c, "dev")
    assert (first["dev_trials_so_far"], first["dev_trials_this_set"], first["dev_candidates_so_far"]) == (1, 1, 1)
    path = os.path.join(env["data"], "trades", "dev.json")
    json.dump(json.load(open(path))[:-1], open(path, "w"))  # a rebuilt set: another fingerprint
    manifest = os.path.join(env["data"], "trades", "manifest.json")
    m = json.load(open(manifest))
    m["dev.json"] = store.sha256_file(path)
    json.dump(m, open(manifest, "w"))
    again = go(env, c, "dev")
    assert (again["dev_trials_so_far"], again["dev_trials_this_set"], again["dev_candidates_so_far"]) == (2, 1, 1)
    assert "2 dev trials so far (1 distinct candidates" in runner.markdown(again)
