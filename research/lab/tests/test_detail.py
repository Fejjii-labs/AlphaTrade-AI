"""Per-trade detail (detail.py, run.py, backfill_detail.py): display data only, never the score."""

from __future__ import annotations

import csv
import json
import os

import backfill_detail
import detail
import schema
import store
from test_run_e2e import env, go, write_cand  # noqa: F401  (env is a fixture)


def runner_run(env, cand):  # noqa: F811
    import run as runner

    return runner.run(cand, "dev", env["data"], config_path=env["cfg"], leaderboard=env["lb"],
                      out_dir=env["out"], quiet=False)


def side(r, taken=True, ladder=((110.0, 0.5),), fills=((1000, 1.0, 95.0, True),)):
    if not taken:
        return {"taken": False, "reason": "skip_direction", "r": 0.0, "exit_ms": None, "hits": 0}
    return {"taken": True, "reason": None, "r": r, "exit_ms": fills[-1][0], "hits": 0,
            "ladder": list(ladder), "fills": list(fills)}


def trade(i, sign=1):
    return {"id": f"t{i}", "symbol": "BTCUSDT", "tf": "1h", "family": "nested", "sign": sign,
            "signal_ms": 1000 * i, "entry_ms": 1000 * i, "entry": 100.0, "stop": 99.0}


META = {"candidate_hash": "a" * 64, "set": "dev", "set_sha256": "b" * 64, "config_sha256": "c" * 64,
        "run_at": "2026-12-04T00:00:00Z", "slippage_bps": 3}


def test_lists_follow_the_score_definitions_and_are_sorted_by_size():
    base = [side(-1.0), side(-1.0), side(-0.5), side(2.0), side(1.0), side(1.0), side(0.0)]
    cand = [side(-0.2), side(1.5), side(-0.9), side(0.5), side(1.4), side(0.0, taken=False), side(3.0)]
    trades = [trade(i, sign=1 if i % 2 == 0 else -1) for i in range(len(base))]
    out = detail.build(trades, ["P1"] * len(base), base, cand, meta=META)
    # improved = baseline losers with a better candidate R; a worse loser (t2) is not listed
    assert [r["id"] for r in out["improved"]] == ["t1", "t0"]
    assert [r["delta"] for r in out["improved"]] == [2.5, 0.8]
    # worsened = baseline winners with a worse candidate R; an improved winner (t4) is not listed
    assert [r["id"] for r in out["worsened"]] == ["t3", "t5"]
    assert out["improved_total"] == 2 and out["worsened_total"] == 2 and out["slots"] == 7
    assert "t6" not in json.dumps(out)  # a flat baseline trade is in neither list
    skipped = out["worsened"][1]["cand"]
    assert skipped == {"taken": False, "reason": "skip_direction", "r": 0.0}
    assert out["improved"][0]["direction"] == "short" and out["improved"][0]["period"] == "P1"


def test_fill_kinds_levels_and_the_cap():
    fills = ((60_000, 0.5, 110.0, False), (120_000, 0.25, 117.123456789012, False), (180_000, 0.25, 99.0, True))
    base = [side(-1.0) for _ in range(60)]
    cand = [side(float(i), ladder=((110.0, 0.5),), fills=fills) for i in range(60)]
    out = detail.build([trade(i) for i in range(60)], ["P"] * 60, base, cand, meta=META)
    assert out["improved_total"] == 60 and len(out["improved"]) == detail.TOP == 50
    assert out["improved"][0]["id"] == "t59" and out["improved"][-1]["id"] == "t10"
    top = out["improved"][0]
    assert top["entry"] == 100.0 and top["stop"] == 99.0
    assert top["cand"]["targets"] == [[110.0, 0.5]] and top["cand"]["exit_ms"] == 180_000
    assert [f[3] for f in top["cand"]["fills"]] == ["target", "other", "stop"]
    assert top["cand"]["fills"][1][2] == 117.1234568  # prices keep 10 significant digits
    assert out["worsened"] == []


def test_build_is_deterministic_and_ties_keep_slot_order():
    base = [side(-1.0) for _ in range(5)]
    cand = [side(0.5) for _ in range(5)]
    trades = [trade(i) for i in range(5)]
    one = detail.build(trades, ["P"] * 5, base, cand, meta=META)
    two = detail.build(trades, ["P"] * 5, base, cand, meta=META)
    assert json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)
    assert [r["id"] for r in one["improved"]] == ["t0", "t1", "t2", "t3", "t4"]


def _stem(env, res):  # noqa: F811
    return os.path.join(env["out"], f"{res['candidate_hash'][:12]}_{res['set']}")


def test_a_dev_run_writes_detail_that_matches_its_score(env):  # noqa: F811
    res = go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    stem = _stem(env, res)
    d = json.load(open(stem + "_detail.json"))
    lvl = res["levels"]["3"]
    assert d["improved_total"] == lvl["losers_fixed"]["count"] == 16
    assert d["worsened_total"] == lvl["winners_broken"]["count"] == 0
    assert d["candidate_hash"] == res["candidate_hash"] and d["set_sha256"] == res["set_sha256"]
    assert d["config_sha256"] == res["config_sha256"] and d["run_at"] == res["run_at"]
    assert d["slippage_bps"] == 3 and d["slots"] == res["slots"]
    row = d["improved"][0]
    assert row["direction"] == "short" and row["cand"] == {"taken": False, "reason": "skip_directions", "r": 0.0}
    assert row["base"]["taken"] and row["base"]["r"] < 0 and row["base"]["fills"][-1][3] == "stop"
    assert len(row["base"]["targets"]) == 3 and row["period"] in ("P1", "P2")


def test_detail_does_not_change_the_result_the_leaderboard_or_the_hash(env, monkeypatch):  # noqa: F811
    cand = write_cand(env, "noshort", skip={"directions": ["short"]})
    with_detail = go(env, cand, "dev")
    stored = json.load(open(_stem(env, with_detail) + ".json"))
    assert "improved" not in stored and "fills" not in json.dumps(stored)
    rows = store.read_leaderboard(env["lb"])
    monkeypatch.setattr("run.write_detail", lambda *a, **k: None)
    without = go(env, cand, "dev")
    assert without["levels"] == with_detail["levels"] and without["passed"] == with_detail["passed"]
    assert without["candidate_hash"] == with_detail["candidate_hash"]
    assert with_detail["candidate_hash"] == schema.candidate_hash(schema.load_candidate(cand))
    again = store.read_leaderboard(env["lb"])
    drop = lambda r: {k: v for k, v in r.items() if k != "timestamp_utc"}  # noqa: E731
    assert len(again) == 2 and drop(again[1]) == drop(rows[0])
    with open(env["lb"], newline="") as handle:
        assert next(csv.reader(handle)) == store.COLUMNS


def test_two_runs_write_the_same_detail_apart_from_the_run_time(env):  # noqa: F811
    cand = write_cand(env, "noshort", skip={"directions": ["short"]})
    res = go(env, cand, "dev")
    first = json.load(open(_stem(env, res) + "_detail.json"))
    go(env, cand, "dev")
    second = json.load(open(_stem(env, res) + "_detail.json"))
    first.pop("run_at"), second.pop("run_at")
    assert first == second


def test_the_holdout_never_gets_a_detail_file(env):  # noqa: F811
    cand = write_cand(env, "noshort", skip={"directions": ["short"]})
    go(env, cand, "dev")
    res = go(env, cand, "holdout")
    assert os.path.exists(_stem(env, res) + ".json")
    assert not os.path.exists(_stem(env, res) + "_detail.json")
    assert sorted(n for n in os.listdir(env["out"]) if n.endswith("_detail.json")) == [
        f"{res['candidate_hash'][:12]}_dev_detail.json"]


def _backfill(env):  # noqa: F811
    config, sha = store.load_config(env["cfg"])
    return dict(backfill_detail.backfill_all(env["out"], env["data"], config, sha, {}))


def test_backfill_writes_only_when_the_replay_reproduces_the_stored_run(env):  # noqa: F811
    cand = write_cand(env, "noshort", skip={"directions": ["short"]})
    res = go(env, cand, "dev")
    go(env, cand, "holdout")
    stem = _stem(env, res)
    original = open(stem + "_detail.json").read()
    result_bytes = open(stem + ".json").read()
    assert _backfill(env) == {os.path.basename(stem) + ".json": "exists",
                              os.path.basename(stem).replace("_dev", "_holdout") + ".json": "skipped: locked set (not opened)"}
    os.remove(stem + "_detail.json")
    rows_before = open(env["lb"]).read()
    assert _backfill(env)[os.path.basename(stem) + ".json"] == "written"
    assert open(stem + "_detail.json").read() == original  # the same bytes the run wrote
    assert open(env["lb"]).read() == rows_before and open(stem + ".json").read() == result_bytes
    assert not os.path.exists(stem.replace("_dev", "_holdout") + "_detail.json")


def test_backfill_refuses_any_mismatch(env):  # noqa: F811
    res = go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    stem = _stem(env, res)
    os.remove(stem + "_detail.json")
    stored = json.load(open(stem + ".json"))

    def attempt(**change):
        json.dump({**stored, **change}, open(stem + ".json", "w"))
        outcome = _backfill(env)[os.path.basename(stem) + ".json"]
        assert not os.path.exists(stem + "_detail.json")
        return outcome

    levels = json.loads(json.dumps(stored["levels"]))
    levels["5"]["diff_per_trade"] += 1e-12
    assert "does not reproduce" in attempt(levels=levels)
    assert "config.json changed" in attempt(config_sha256="0" * 64)
    assert "trade set differs" in attempt(set_sha256="0" * 64)
    assert "hash differs" in attempt(candidate={**stored["candidate"], "skip": {}})
    assert "does not reproduce" in attempt(slots=stored["slots"] + 1)
    json.dump({"rows": []}, open(stem + ".json", "w"))  # another report in the folder
    assert _backfill(env)[os.path.basename(stem) + ".json"] == "skipped: not a run result"


def test_backfill_skips_a_holdout_file_by_name_without_opening_it(env, monkeypatch):  # noqa: F811
    res = go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    holdout = os.path.join(env["out"], f"{res['candidate_hash'][:12]}_holdout.json")
    open(holdout, "w").write("{ this is not JSON")  # would raise if it were parsed
    opened = []
    real_open = open

    def spy(path, *a, **k):
        opened.append(str(path))
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", spy)
    out = _backfill(env)
    monkeypatch.undo()
    assert out[os.path.basename(holdout)] == "skipped: locked set (not opened)"
    assert not any("holdout" in os.path.basename(path) for path in opened)
    assert backfill_detail.result_set("05caadabdea9_dev.json") == "dev"
    assert backfill_detail.result_set("05caadabdea9_dev_detail.json") is None
    assert backfill_detail.result_set("losers_dev.json") is None


def test_backfill_reports_a_bad_file_and_still_handles_the_others(env, capsys):  # noqa: F811
    good = go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    os.remove(_stem(env, good) + "_detail.json")
    stored = json.load(open(_stem(env, good) + ".json"))
    broken = os.path.join(env["out"], "000000000000_dev.json")  # sorts first: not valid JSON
    open(broken, "w").write("{ nope")
    partial = os.path.join(env["out"], "111111111111_dev.json")  # a result missing a field
    json.dump({k: v for k, v in stored.items() if k != "config_sha256"}, open(partial, "w"))
    out = _backfill(env)
    assert out["000000000000_dev.json"].startswith("skipped: could not use this file (JSONDecodeError")
    assert out["111111111111_dev.json"].startswith("skipped: could not use this file (KeyError")
    assert out[os.path.basename(_stem(env, good)) + ".json"] == "written"
    assert capsys.readouterr().err.count("WARNING:") == 2
    assert backfill_detail.main(["--data", env["data"], "--results", env["out"], "--config", env["cfg"]]) == 0


def test_a_failing_detail_write_never_costs_the_run_or_its_report(env, monkeypatch, capsys):  # noqa: F811
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("detail.build", boom)
    res = runner_run(env, write_cand(env, "noshort", skip={"directions": ["short"]}))
    captured = capsys.readouterr()
    assert res["passed"] and "# noshort on dev: PASS" in captured.out  # the report still prints
    assert "WARNING: per-trade detail not written (OSError: disk full)" in captured.err
    stem = _stem(env, res)
    assert os.path.exists(stem + ".json") and len(store.read_leaderboard(env["lb"])) == 1
    assert not os.path.exists(stem + "_detail.json")


def test_the_detail_file_is_written_whole(env):  # noqa: F811
    res = go(env, write_cand(env, "noshort", skip={"directions": ["short"]}), "dev")
    assert sorted(n for n in os.listdir(env["out"]) if "detail" in n) == [
        f"{res['candidate_hash'][:12]}_dev_detail.json"]  # no .tmp left behind
