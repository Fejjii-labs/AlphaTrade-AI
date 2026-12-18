#!/usr/bin/env python3
"""Write per-file backend test seconds from JUnit XML, for balancing the CI shards.

Usage:
  python3 scripts/ci-test-durations.py <junit.xml>... > backend/tests/support/test_durations.json

Feed it every shard's ``full-backend-junit.xml`` from one complete ``backend-full``
run. The file only balances the shards (``backend/tests/support/ci_sharding.py``);
a stale or missing entry never drops a test.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

BACKEND = Path(__file__).resolve().parents[1] / "backend"


def test_file(classname: str) -> str | None:
    """``tests.test_x.TestClass`` -> ``tests/test_x.py`` (the longest prefix that exists)."""
    parts = classname.split(".")
    for end in range(len(parts), 0, -1):
        candidate = "/".join(parts[:end]) + ".py"
        if (BACKEND / candidate).is_file():
            return candidate
    return None


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__, file=sys.stderr)
        return 2
    seconds: dict[str, float] = defaultdict(float)
    for path in paths:
        for case in ElementTree.parse(path).getroot().iter("testcase"):
            name = test_file(case.get("classname", ""))
            if name is not None:
                seconds[name] += float(case.get("time") or 0)
    json.dump({k: round(seconds[k], 1) for k in sorted(seconds)}, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
