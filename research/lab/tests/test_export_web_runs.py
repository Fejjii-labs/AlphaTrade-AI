"""export_web: the per-run files of the Results comparison charts (breakdowns + trade lists)."""

from __future__ import annotations

import csv
import json
import os
import shutil

import detail
import export_web
import pytest
import store

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


@pytest.fixture
def lab(tmp_path):
    """A copy of the lab inputs export_web reads, with the stored dev results but no detail."""
    for name in ("leaderboard.csv", "config.json", "trade_sets.json"):
        shutil.copy(os.path.join(LAB, name), tmp_path / name)
    shutil.copytree(os.path.join(LAB, "candidates"), tmp_path / "candidates")
    os.makedirs(tmp_path / "results")
    for name in os.listdir(os.path.join(LAB, "results")):
        if name.endswith("_dev.json"):
            shutil.copy(os.path.join(LAB, "results", name), tmp_path / "results" / name)
    return tmp_path


def _rows(lab):
    """Dev rows only: the fixture copies dev results, and locked (holdout) rows never get a file."""
    return [r for r in store.read_leaderboard(str(lab / "leaderboard.csv")) if r["set"] == "dev"]


def _dev_runs(lab):
    return [r for r in export_web.runs(str(lab)) if r["set"] == "dev"]


def _side(r, kind="stop"):
    return {"taken": True, "reason": None, "r": r, "exit_ms": 1_700_003_600_000, "hits": 0,
            "ladder": [(110.0, 0.5)], "fills": [(1_700_003_600_000, 1.0, 99.0, kind == "stop")]}


def _write_detail(lab, row, n=3, **meta_change):
    stem = lab / "results" / f"{row['candidate_hash'][:12]}_{row['set']}"
    result = json.loads((lab / "results" / f"{stem.name}.json").read_text())
    trades = [{"id": f"nested-BTCUSDT-1h-{i}-long", "symbol": "BTCUSDT", "tf": "1h", "family": "nested",
               "sign": 1, "signal_ms": 1_700_000_000_000 + i, "entry_ms": 1_700_000_000_000 + i,
               "entry": 100.0, "stop": 99.0} for i in range(2 * n)]
    base = [_side(-1.0) for _ in range(n)] + [_side(2.0) for _ in range(n)]
    cand = [_side(0.5 + i) for i in range(n)] + [
        {"taken": False, "reason": "trend_4h", "r": 0.0, "exit_ms": None, "hits": 0} for _ in range(n)]
    meta = {k: result[k] for k in ("candidate_hash", "set", "set_sha256", "config_sha256", "run_at")}
    meta["slippage_bps"] = result["primary_slippage_bps"]
    payload = detail.build(trades, ["2023-11..2024-10"] * (2 * n), base, cand, meta={**meta, **meta_change})
    (lab / "results" / f"{stem.name}_detail.json").write_text(json.dumps(payload))
    return stem.name + ".json"


def test_every_stored_dev_run_gets_a_breakdown_file_without_trade_lists(lab):
    files = export_web.run_files(str(lab))
    rows = _rows(lab)
    stored = set(os.listdir(lab / "results"))
    want = {next(n for n in export_web.result_names(r) if n in stored) for r in rows}
    assert sorted(files) == sorted(want)  # one file per stored run: a re-run under a new config keeps both
    for run in _dev_runs(lab):
        assert run["detail"]["trades"] is False and run["detail"]["file"] in files
        payload = json.loads(files[run["detail"]["file"]])
        assert payload["lists"] is None and payload["fingerprint"] == run["fingerprint"]
        assert payload["trades"] == run["trades"] and payload["slippageBps"] == run["slippageBps"]
        assert sum(b["trades"] for b in payload["breakdowns"]["coin"]) == run["trades"]
        assert sum(b["trades"] for b in payload["breakdowns"]["timeframe"]) == run["trades"]
        assert [b["label"] for b in payload["breakdowns"]["period"]] == ["2023-11..2024-10", "2024-11..2025-10"]
        assert [b["label"] for b in payload["breakdowns"]["timeframe"]] == ["15m", "30m", "1h"]
        # the breakdowns are the stored aggregates, rounded
        result = json.loads((lab / "results" / run["detail"]["file"]).read_text())
        stored = result["levels"]["3"]["by_coin"]
        for b in payload["breakdowns"]["coin"]:
            assert b["diff"] == round(stored[b["label"]]["diff_per_trade"], 4)
            assert b["countChange"] == stored[b["label"]]["trade_count_change"]


def test_a_matching_detail_file_adds_the_trade_lists(lab):
    row = _rows(lab)[0]
    name = _write_detail(lab, row)
    payload = json.loads(export_web.run_files(str(lab))[name])
    lists = payload["lists"]
    assert lists["improvedTotal"] == 3 and lists["worsenedTotal"] == 3
    assert [t["delta"] for t in lists["improved"]] == [3.5, 2.5, 1.5]
    top = lists["improved"][0]
    assert top["entryTime"] == 1_700_000_000 and top["entry"] == 100.0 and top["stop"] == 99.0
    assert top["cand"] == {"taken": True, "r": 2.5, "targets": [[110.0, 0.5]],
                           "fills": [[1_700_003_600, 1.0, 99.0, "stop"]], "exitTime": 1_700_003_600}
    assert lists["worsened"][0]["cand"] == {"taken": False, "r": 0, "reason": "trend_4h"}
    assert "candles" not in json.dumps(payload) and "signal_ms" not in json.dumps(payload)
    by_file = {r["detail"]["file"]: r["detail"]["trades"] for r in _dev_runs(lab)}
    assert by_file[name] is True and sum(by_file.values()) == 1


@pytest.mark.parametrize("change", [
    {"candidate_hash": "0" * 64}, {"set_sha256": "0" * 64}, {"config_sha256": "0" * 64},
    {"run_at": "2020-01-01T00:00:00Z"}, {"slippage_bps": 5}, {"set": "holdout"},
])
def test_a_detail_file_of_another_run_is_ignored(lab, change):
    name = _write_detail(lab, _rows(lab)[0], **change)
    assert json.loads(export_web.run_files(str(lab))[name])["lists"] is None


def _append(lab, row):
    with open(lab / "leaderboard.csv", "a", newline="") as handle:
        csv.DictWriter(handle, fieldnames=store.COLUMNS).writerow(row)


def test_holdout_rows_never_get_a_file_even_when_a_result_exists(lab):
    row = dict(_rows(lab)[0], set="holdout")
    stem = f"{row['candidate_hash'][:12]}"
    result = json.loads((lab / "results" / f"{stem}_dev.json").read_text())
    (lab / "results" / f"{stem}_holdout.json").write_text(json.dumps({**result, "set": "holdout"}))
    _append(lab, row)
    files = export_web.run_files(str(lab))
    assert not any("holdout" in name for name in files)
    fingerprint = row["candidate_hash"][:8]
    holdout = [r for r in export_web.runs(str(lab)) if r["set"] == "holdout" and r["fingerprint"] == fingerprint]
    assert len(holdout) == 1 and holdout[0]["detail"] is None
    assert all(r["detail"] is None for r in export_web.runs(str(lab)) if r["set"] == "holdout")


def test_an_older_run_of_a_rerun_candidate_gets_no_file(lab):
    rows = _rows(lab)
    # A candidate with exactly one run so far (later loops may re-run any candidate).
    once = next(r for r in rows if sum(x["candidate_hash"] == r["candidate_hash"] for x in rows) == 1)
    row = dict(once, timestamp_utc="2026-12-09T00:00:00Z")  # a later re-run, result not stored
    _append(lab, row)
    runs = [r for r in export_web.runs(str(lab)) if r["fingerprint"] == row["candidate_hash"][:8]]
    assert [r["detail"] is None for r in runs] == [True, False]  # newest first: the re-run has none


def test_export_is_deterministic_and_within_the_size_budget(lab):
    for row in _rows(lab)[:2]:
        _write_detail(lab, row, n=60)
    one, two = export_web.run_files(str(lab)), export_web.run_files(str(lab))
    assert one == two and list(one) == sorted(one)
    full = json.loads(one[f"{_rows(lab)[0]['candidate_hash'][:12]}_dev.json"])
    assert len(full["lists"]["improved"]) == 50 and full["lists"]["improvedTotal"] == 60
    assert all(len(text.encode()) <= export_web.MAX_RUN_FILE_BYTES for text in one.values())
    assert all(text.endswith("\n") and "\n" not in text[:-1] for text in one.values())


def test_stale_missing_and_orphan_files_are_reported_and_cleaned(lab, tmp_path):
    files = export_web.run_files(str(lab))
    out = tmp_path / "runs"
    assert export_web.stale_run_files(str(out), files) == sorted(files)
    export_web.write_run_files(str(out), files)
    assert export_web.stale_run_files(str(out), files) == []
    first = sorted(files)[0]
    (out / first).write_text("{}\n")
    (out / "aaaaaaaaaaaa_dev.json").write_text("{}\n")
    (out / "README.txt").write_text("kept: not a run file")
    assert export_web.stale_run_files(str(out), files) == [first, "aaaaaaaaaaaa_dev.json"]
    export_web.write_run_files(str(out), files)
    assert export_web.stale_run_files(str(out), files) == []
    assert not (out / "aaaaaaaaaaaa_dev.json").exists() and (out / "README.txt").exists()


def test_an_unreadable_or_malformed_detail_file_is_skipped_with_a_warning(lab, capsys):
    rows = _rows(lab)
    bad = _write_detail(lab, rows[0])
    (lab / "results" / bad.replace(".json", "_detail.json")).write_text("{ not JSON")
    partial = _write_detail(lab, rows[1])
    path = lab / "results" / partial.replace(".json", "_detail.json")
    broken = json.loads(path.read_text())
    del broken["improved"][0]["base"]
    path.write_text(json.dumps(broken))
    good = _write_detail(lab, rows[2])
    files = export_web.run_files(str(lab))
    assert json.loads(files[bad])["lists"] is None and json.loads(files[partial])["lists"] is None
    assert json.loads(files[bad])["breakdowns"]["coin"]  # the run keeps its breakdowns
    assert json.loads(files[good])["lists"]["improvedTotal"] == 3
    err = capsys.readouterr().err
    assert f"{bad[:-5]}_detail.json skipped" in err and f"{partial[:-5]}_detail.json skipped" in err
    by_file = {r["detail"]["file"]: r["detail"]["trades"] for r in _dev_runs(lab)}
    assert (by_file[bad], by_file[partial], by_file[good]) == (False, False, True)


def test_an_oversized_file_is_trimmed_to_the_budget_not_refused(lab, monkeypatch):
    row = _rows(lab)[0]
    name = _write_detail(lab, row, n=60)
    full = export_web.run_files(str(lab))[name]
    assert len(json.loads(full)["lists"]["improved"]) == 50
    monkeypatch.setattr(export_web, "MAX_RUN_FILE_BYTES", len(full.encode()) - 1)
    text = export_web.run_files(str(lab))[name]
    lists = json.loads(text)["lists"]
    assert len(text.encode()) <= export_web.MAX_RUN_FILE_BYTES
    assert len(lists["improved"]) == 25 and len(lists["worsened"]) == 25
    assert lists["improvedTotal"] == 60 and lists["worsenedTotal"] == 60  # totals stay honest
    assert [t["delta"] for t in lists["improved"]] == sorted((t["delta"] for t in lists["improved"]), reverse=True)
    assert lists["improved"][0] == json.loads(full)["lists"]["improved"][0]  # the biggest are kept
    monkeypatch.setattr(export_web, "MAX_RUN_FILE_BYTES", 1200)  # smaller than any list: lists end empty
    tiny = json.loads(export_web.run_files(str(lab))[name])
    assert tiny["lists"]["improved"] == [] and tiny["lists"]["improvedTotal"] == 60
    assert export_web.run_files(str(lab)) == export_web.run_files(str(lab))  # still deterministic
