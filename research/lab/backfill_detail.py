"""Add the per-trade detail file to a dev run that was stored before detail existed.

  python -I research/lab/backfill_detail.py --data <dir> [--results research/lab/results]

For every stored ``results/<hash12>_<set>.json`` of an UNLOCKED set without a detail file, this
replays the stored candidate offline and writes ``<hash12>_<set>_detail.json`` ONLY when the replay
reproduces the stored run exactly:

- the candidate hash of the stored candidate equals the stored hash;
- ``config.json`` and the trade set have the stored SHA-256;
- ``stats.compare`` at every slippage level equals the stored ``levels`` (exact equality).

Anything else is reported as ``skipped`` and nothing is written for that run. It never appends a
leaderboard row, never rewrites a result file and refuses a locked set: a result file of a locked
set is skipped by its name, before it is opened, and the holdout trade set is never read. A file
that cannot be read or lacks a field is reported and skipped; the others still run. Deterministic; no LLM, no API key, no network. Exit code 0; the summary lists each run.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run as runner  # noqa: E402
import schema  # noqa: E402
import store  # noqa: E402

RESULT_RE = re.compile(r"^[0-9a-f]{12}_([a-z]+)\.json$")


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
    rules = config.get("baseline_rules")
    base = runner.replay_all(trades, runner.BASELINE, data, slips, markets, rules)
    new = runner.replay_all(trades, cand, data, slips, markets, rules)
    levels = json.loads(json.dumps(runner.score(trades, labels, base, new, slips)))
    if len(trades) != stored["slots"] or levels != stored["levels"]:
        return "skipped: the replay does not reproduce the stored numbers exactly"
    runner.write_detail(stem, trades, labels, base, new, stored)
    return "written"


def result_set(name: str) -> str | None:
    """The set in a result file's name (``<hash12>_<set>.json``), or None for any other file."""
    match = RESULT_RE.match(name)
    return match.group(1) if match else None


def backfill_all(results: str, data: str, config: dict, config_sha: str, markets: dict):
    """Yield (file name, outcome) for every result file. One bad file never stops the rest."""
    for path in sorted(glob.glob(os.path.join(results, "*.json"))):
        name = os.path.basename(path)
        set_name = result_set(name)
        if set_name is None:
            continue  # another report in the folder (or a detail file)
        if set_name not in config["sets"] or config["sets"][set_name].get("locked"):
            yield name, "skipped: locked set (not opened)"
            continue
        try:
            outcome = backfill_one(path, data, config, config_sha, markets)
        except store.LabError as exc:
            outcome = f"skipped: {exc}"
        except (KeyError, TypeError, ValueError, OSError) as exc:  # malformed or unreadable
            outcome = f"skipped: could not use this file ({type(exc).__name__}: {exc})"
            print(f"WARNING: {name}: {outcome}", file=sys.stderr)
        yield name, outcome


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--results", default=os.path.join(HERE, "results"))
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    a = ap.parse_args(argv)
    config, config_sha = store.load_config(a.config)
    markets: dict = {}
    for name, outcome in backfill_all(a.results, a.data, config, config_sha, markets):
        print(f"{name}: {outcome}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
