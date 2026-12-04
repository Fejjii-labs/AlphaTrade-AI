"""The web app's Research lab JSON must match a fresh export of research/lab/leaderboard.csv."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "research" / "lab" / "export_web.py"
_spec = importlib.util.spec_from_file_location("research_lab_export_web", SCRIPT)
assert _spec is not None and _spec.loader is not None
export_web = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export_web)

COMMITTED = Path(export_web.DEFAULT_OUT)


def test_committed_json_matches_a_fresh_export() -> None:
    fresh = export_web.render(export_web.build())
    assert COMMITTED.read_text(encoding="utf-8") == fresh, (
        "frontend research-lab.json is stale: run python -I research/lab/export_web.py"
    )
    assert export_web.main(["--check"]) == 0


def test_every_leaderboard_row_is_exported_newest_first() -> None:
    with (REPO / "research" / "lab" / "leaderboard.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    runs = export_web.build()["runs"]
    assert len(runs) == len(rows)
    stamps = [run["timestamp"] for run in runs]
    assert stamps == sorted(stamps, reverse=True)
    assert sum(run["passed"] for run in runs) == sum(row["passed"] == "1" for row in rows)


def test_check_fails_on_a_stale_file(tmp_path: Path) -> None:
    stale = tmp_path / "research-lab.json"
    stale.write_text(json.dumps({"runs": []}), encoding="utf-8")
    assert export_web.main(["--check", "--out", str(stale)]) == 1
    assert export_web.main(["--check", "--out", str(tmp_path / "missing.json")]) == 1


def test_pass_rule_text_follows_config() -> None:
    config = json.loads((REPO / "research" / "lab" / "config.json").read_text(encoding="utf-8"))
    rule = export_web.build()["passRule"]
    assert rule["primarySlippageBps"] == config["primary_slippage_bps"]
    by_set = {item["set"]: item for item in rule["sets"]}
    for name in ("dev", "holdout"):
        expected = config["pass_rule"][name]
        assert by_set[name]["minDiffRPerTrade"] == expected["min_diff_r_per_trade"]
        assert by_set[name]["minPeriodsBetter"] == expected["min_periods_better"]
        assert f"at least {expected['min_periods_better']} of" in by_set[name]["text"]
    assert "95% interval above zero" in by_set["holdout"]["text"]
    assert "95% interval" not in by_set["dev"]["text"]


def test_humanised_titles_and_findings_sources() -> None:
    assert export_web.humanise("stop-be-after-tp1") == "Stop break-even after TP1"
    assert export_web.humanise("filter-trend-4h") == "Filter trend 4h"
    for finding in export_web.FINDINGS:
        assert (REPO / finding["source"]).is_file(), finding["source"]
        assert "crypto" not in finding["text"].lower()


RUNS_DIR = Path(export_web.DEFAULT_RUNS_OUT)


def test_committed_per_run_files_match_a_fresh_export() -> None:
    fresh = export_web.run_files()
    assert export_web.stale_run_files(str(RUNS_DIR), fresh) == [], (
        "frontend/public/research-lab/runs is stale: run python -I research/lab/export_web.py"
    )
    assert fresh == export_web.run_files()  # deterministic
    for name, text in fresh.items():
        assert len(text.encode("utf-8")) <= export_web.MAX_RUN_FILE_BYTES, name
        assert "candles" not in text


def test_check_fails_on_stale_per_run_files(tmp_path: Path) -> None:
    assert export_web.main(["--check", "--runs-out", str(tmp_path / "none")]) == 1
    runs_out = tmp_path / "runs"
    export_web.write_run_files(str(runs_out), export_web.run_files())
    assert export_web.main(["--check", "--runs-out", str(runs_out)]) == 0
    (runs_out / "0123456789ab_dev.json").write_text("{}\n", encoding="utf-8")
    assert export_web.main(["--check", "--runs-out", str(runs_out)]) == 1


def test_run_detail_pointers_follow_the_files_and_the_holdout_has_none() -> None:
    files = export_web.run_files()
    runs = export_web.build()["runs"]
    pointed = {run["detail"]["file"] for run in runs if run["detail"] is not None}
    assert pointed == set(files)
    for run in runs:
        if run["set"] != "dev":
            assert run["detail"] is None
        elif run["detail"] is not None:
            payload = json.loads(files[run["detail"]["file"]])
            assert (payload["lists"] is not None) == run["detail"]["trades"]
            assert payload["set"] == "dev" and payload["fingerprint"] == run["fingerprint"]
            if payload["lists"] is not None:
                assert payload["lists"]["improvedTotal"] == run["losersFixed"]
                assert payload["lists"]["worsenedTotal"] == run["winnersBroken"]
                assert len(payload["lists"]["improved"]) <= 50 >= len(payload["lists"]["worsened"])
