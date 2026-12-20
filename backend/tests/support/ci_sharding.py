"""CI shards for the backend suite, and the ``postgres`` marker.

``--shard=K/N`` keeps the test files assigned to shard K (1-based) of N. A file is
never split, so module fixtures still run once. Files are packed longest first onto
the lightest shard using the per-file seconds in ``test_durations.json``; a file that
is not listed there weighs ``DEFAULT_SECONDS_PER_TEST`` per test. Every shard collects
the whole suite and computes the same split, so the shards are disjoint and together
run every collected test. Stale durations only unbalance the shards; they never drop
a test. Refresh the file with ``scripts/ci-test-durations.py``.

``--shard-report=PATH`` writes the counts (collected, selected, outcomes) that the CI
gate job adds up to prove the shards covered the whole selection.

A test gets the ``postgres`` marker when its module, a ``tests.*`` helper module it
imports, or a module that defines one of the fixtures it uses mentions PostgreSQL.
``-m postgres`` then selects every test that can reach the database, with no hand-kept
list: a new PostgreSQL test is picked up the day it is written. Over-selection (a unit
test in a PostgreSQL module) only costs time.
"""

from __future__ import annotations

import json
import re
import sys
from functools import cache
from pathlib import Path
from types import ModuleType

import pytest

DURATIONS_FILE = Path(__file__).with_name("test_durations.json")
# Mean seconds per test in the last complete hosted run (7,053 s / 11,689 tests).
DEFAULT_SECONDS_PER_TEST = 0.6
_POSTGRES = re.compile(r"postgres", re.IGNORECASE)
# The session hooks there mention PostgreSQL for every test.
_NOT_EVIDENCE = frozenset({"tests.conftest", __name__})
_COLLECTED = pytest.StashKey[int]()
_SELECTED = pytest.StashKey[int]()
_OUTCOMES = ("passed", "failed", "error", "skipped", "xfailed", "xpassed")


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("ci shards")
    group.addoption("--shard", default=None, help="Run shard K of N test files, as K/N.")
    group.addoption("--shard-report", default=None, help="Write shard counts as JSON here.")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "postgres: the test or one of its fixtures can use PostgreSQL (automatic)."
    )


def parse_shard(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)/(\d+)", value.strip())
    if match is None:
        raise pytest.UsageError(f"--shard must look like K/N, got {value!r}")
    index, total = int(match[1]), int(match[2])
    if not 1 <= index <= total:
        raise pytest.UsageError(f"--shard {value!r}: K must be between 1 and N")
    return index, total


def assign_shards(weights: dict[str, float], total: int) -> dict[str, int]:
    """Map each file to a shard in ``1..total``: heaviest first onto the lightest shard."""
    loads = [0.0] * total
    assigned: dict[str, int] = {}
    for path in sorted(weights, key=lambda p: (-weights[p], p)):
        lightest = min(range(total), key=lambda i: (loads[i], i))
        loads[lightest] += weights[path]
        assigned[path] = lightest + 1
    return assigned


def load_durations(path: Path = DURATIONS_FILE) -> dict[str, float]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): float(v) for k, v in raw.items() if isinstance(v, int | float)}


def file_weights(counts: dict[str, int], durations: dict[str, float]) -> dict[str, float]:
    return {
        path: durations.get(path, count * DEFAULT_SECONDS_PER_TEST)
        for path, count in counts.items()
    }


@cache
def _module_mentions_postgres(name: str) -> bool:
    if name in _NOT_EVIDENCE:
        return False
    module = sys.modules.get(name)
    source = getattr(module, "__file__", None)
    if not source or not source.endswith(".py"):
        return False
    try:
        return bool(_POSTGRES.search(Path(source).read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


@cache
def _test_helper_modules(name: str) -> frozenset[str]:
    """``tests.*`` modules whose functions, classes or selves a test module imported."""
    found = set()
    for value in vars(sys.modules[name]).values():
        owner = (
            value.__name__ if isinstance(value, ModuleType) else getattr(value, "__module__", "")
        )
        if isinstance(owner, str) and owner.startswith("tests.") and owner != name:
            found.add(owner)
    return frozenset(found)


def uses_postgres(item: pytest.Item) -> bool:
    module = getattr(item, "module", None)
    names = {module.__name__, *_test_helper_modules(module.__name__)} if module else set()
    info = getattr(item, "_fixtureinfo", None)
    for definitions in getattr(info, "name2fixturedefs", {}).values():
        for definition in definitions:
            # An autouse fixture from a plugin module applies to every test, so it is no
            # evidence; one in the test's own module is covered by the module check.
            if getattr(definition, "_autouse", False):
                continue
            names.add(getattr(definition.func, "__module__", "") or "")
    return any(_module_mentions_postgres(name) for name in names if name)


def pytest_itemcollected(item: pytest.Item) -> None:
    # Before -m filtering, which runs in pytest_collection_modifyitems.
    if uses_postgres(item):
        item.add_marker(pytest.mark.postgres)


def _file_of(item: pytest.Item) -> str:
    return item.nodeid.split("::", 1)[0]


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Runs after -m / -k deselection, so the shards split what is left."""
    config.stash[_COLLECTED] = len(items)
    config.stash[_SELECTED] = len(items)
    value = config.getoption("--shard")
    if not value:
        return
    index, total = parse_shard(value)
    counts: dict[str, int] = {}
    for item in items:
        counts[_file_of(item)] = counts.get(_file_of(item), 0) + 1
    assigned = assign_shards(file_weights(counts, load_durations()), total)
    keep = [item for item in items if assigned[_file_of(item)] == index]
    drop = [item for item in items if assigned[_file_of(item)] != index]
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep
    config.stash[_SELECTED] = len(keep)


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, exitstatus: int, config: pytest.Config
) -> None:
    target = config.getoption("--shard-report")
    if not target:
        return
    value = config.getoption("--shard")
    index, total = parse_shard(value) if value else (1, 1)
    stats = terminalreporter.stats
    report = {
        "shard": index,
        "shards": total,
        "collected": config.stash.get(_COLLECTED, 0),
        "selected": config.stash.get(_SELECTED, 0),
        "exitstatus": int(exitstatus),
        **{name: len(stats.get(name, [])) for name in _OUTCOMES},
    }
    Path(target).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
