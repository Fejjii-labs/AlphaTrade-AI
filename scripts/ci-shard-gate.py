#!/usr/bin/env python3
"""Check the backend shard reports add up to one complete, clean run.

Usage: python3 scripts/ci-shard-gate.py --shards N [--skip-baseline B] <shard-report.json>...

Each shard writes a report with ``pytest --shard=K/N --shard-report=PATH``
(``backend/tests/support/ci_sharding.py``). This fails unless shards 1..N each reported
once, all saw the same collected count, their selections add up to it, nothing failed
or errored, and the total skips stay within the baseline (the same rule as
``scripts/ci-skip-guard.sh``: an extra skip is usually a PostgreSQL fixture that did
not run). The baseline defaults to $CI_FULL_SKIP_BASELINE, then 1.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def check(reports: list[dict[str, int]], shards: int, skip_baseline: int) -> list[str]:
    problems: list[str] = []
    seen = sorted(int(r.get("shard", 0)) for r in reports)
    if seen != list(range(1, shards + 1)):
        problems.append(f"expected one report per shard 1..{shards}, got shards {seen}")
    if any(int(r.get("shards", 0)) != shards for r in reports):
        problems.append(f"a report was written for a split other than {shards} shards")
    collected = {int(r.get("collected", -1)) for r in reports}
    if len(collected) != 1:
        problems.append(f"shards collected different suites: {sorted(collected)}")
    selected = sum(int(r.get("selected", 0)) for r in reports)
    if len(collected) == 1 and selected != next(iter(collected)):
        problems.append(f"shards selected {selected} tests in total, collected {collected.pop()}")
    if not selected:
        problems.append("the shards selected no tests")
    for report in reports:
        bad = int(report.get("failed", 0)) + int(report.get("error", 0))
        if bad or int(report.get("exitstatus", 1)) != 0:
            problems.append(
                f"shard {report.get('shard')}: {bad} failed/error, exit {report.get('exitstatus')}"
            )
    skipped = sum(int(r.get("skipped", 0)) for r in reports)
    if skipped > skip_baseline:
        problems.append(
            f"{skipped} tests skipped; the baseline is {skip_baseline}. Check the PostgreSQL URLs."
        )
    return problems


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, required=True)
    parser.add_argument(
        "--skip-baseline", type=int, default=int(os.environ.get("CI_FULL_SKIP_BASELINE", "1"))
    )
    parser.add_argument("reports", nargs="+")
    args = parser.parse_args(argv)
    try:
        reports = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.reports]
    except (OSError, ValueError) as exc:
        print(f"Cannot read a shard report: {exc}", file=sys.stderr)
        return 1
    problems = check(reports, args.shards, args.skip_baseline)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    totals = {
        key: sum(int(r.get(key, 0)) for r in reports)
        for key in ("selected", "passed", "skipped", "xfailed", "xpassed")
    }
    print(
        f"{args.shards} shards ran {totals['selected']} of {reports[0]['collected']} "
        f"collected tests: {totals['passed']} passed, {totals['skipped']} skipped "
        f"(baseline {args.skip_baseline}), {totals['xfailed']} xfailed, "
        f"{totals['xpassed']} xpassed."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
