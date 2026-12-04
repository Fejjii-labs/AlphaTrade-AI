"""Add the per-trade detail file to a dev run that was stored before detail existed.

  python -I research/lab/backfill_detail.py --data <dir> [--results research/lab/results]

For every stored ``results/<hash12>_<set>.json`` of an UNLOCKED set without a detail file, this
replays the stored candidate offline and writes ``<hash12>_<set>_detail.json`` ONLY when the replay
reproduces the stored run exactly:

- the candidate hash of the stored candidate equals the stored hash;
- ``config.json`` and the trade set have the stored SHA-256;
- ``stats.compare`` at every slippage level equals the stored ``levels`` (exact equality).

Anything else is reported as ``skipped`` and nothing is written for that run. It never appends a
leaderboard row, never rewrites a result file and refuses a locked set (the holdout is not even
read). Deterministic; no LLM, no API key, no network. Exit code 0; the summary lists each run.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run as runner  # noqa: E402
import schema  # noqa: E402
import store  # noqa: E402


def backfill_one(result_path: str, data: str, config: dict, config_sha: str, markets: dict) -> str:
    """Return "written", "exists" or "skipped: <why>" for one stored result."""
    with open(result_path) as handle:
        stored = json.load(handle)
    if not isinstance(stored, dict) or not {"set", "levels", "candidate", "candidate_hash"} <= set(stored):
        return "skipped: not a run result"
    set_name = stored["set"]
    if set_name not in config["sets"] or config["sets"][set_name].get("locked"):
        return "skipped: locked set"
    stem = result_path[: -len(".json")]
    if os.path.exists(stem + "_detail.json"):
        return "exists"
    if stored["config_sha256"] != config_sha:
        return "skipped: config.json changed since the run"
    cand = stored["candidate"]  # the normalized candidate exactly as it was run
    if schema.candidate_hash(cand) != stored["candidate_hash"]:
        return "skipped: candidate hash differs"
    trades, set_sha = store.load_trade_set(data, set_name, config)
    if set_sha != stored["set_sha256"]:
        return "skipped: trade set differs from the run's set"
    trades, labels, _ = runner.assign_periods(trades, config["sets"][set_name]["periods"])
    slips = config["slippage_bps"]
    base = runner.replay_all(trades, runner.BASELINE, data, slips, markets)
    new = runner.replay_all(trades, cand, data, slips, markets)
    levels = json.loads(json.dumps(runner.score(trades, labels, base, new, slips)))
    if len(trades) != stored["slots"] or levels != stored["levels"]:
        return "skipped: the replay does not reproduce the stored numbers exactly"
    runner.write_detail(stem, trades, labels, base, new, stored)
    return "written"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--results", default=os.path.join(HERE, "results"))
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    a = ap.parse_args(argv)
    config, config_sha = store.load_config(a.config)
    markets: dict = {}
    for path in sorted(glob.glob(os.path.join(a.results, "*.json"))):
        name = os.path.basename(path)
        if name.endswith("_detail.json") or name.count("_") != 1:
            continue
        try:
            outcome = backfill_one(path, a.data, config, config_sha, markets)
        except store.LabError as exc:
            outcome = f"skipped: {exc}"
        print(f"{name}: {outcome}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
