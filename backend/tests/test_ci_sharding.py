"""CI shards split the backend suite without dropping a test, and the gate proves it."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import ci_sharding

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
_SPEC = importlib.util.spec_from_file_location("ci_shard_gate", ROOT / "scripts/ci-shard-gate.py")
assert _SPEC is not None and _SPEC.loader is not None
gate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gate)


@pytest.mark.parametrize(
    ("value", "expected"), [("1/8", (1, 8)), ("8/8", (8, 8)), (" 2/3 ", (2, 3))]
)
def test_shard_option_parses(value: str, expected: tuple[int, int]) -> None:
    assert ci_sharding.parse_shard(value) == expected


@pytest.mark.parametrize("value", ["0/8", "9/8", "1", "1/0", "a/b", "-1/2"])
def test_bad_shard_option_is_a_usage_error(value: str) -> None:
    with pytest.raises(pytest.UsageError):
        ci_sharding.parse_shard(value)


@pytest.mark.parametrize("total", [1, 2, 7, 8, 13])
def test_every_file_lands_in_exactly_one_shard_and_the_split_is_stable(total: int) -> None:
    weights = ci_sharding.load_durations()
    assert len(weights) > 500  # the committed timings were really read
    assigned = ci_sharding.assign_shards(weights, total)
    assert set(assigned) == set(weights)
    assert set(assigned.values()) <= set(range(1, total + 1))
    assert assigned == ci_sharding.assign_shards(dict(reversed(weights.items())), total)
    loads = [sum(w for p, w in weights.items() if assigned[p] == k) for k in range(1, total + 1)]
    # Longest-first packing: no shard exceeds the ideal share by more than one file.
    assert max(loads) <= sum(loads) / total + max(weights.values())


def test_unknown_files_weigh_by_their_test_count() -> None:
    weights = ci_sharding.file_weights({"tests/a.py": 10, "tests/b.py": 2}, {"tests/b.py": 50.0})
    assert weights == {"tests/a.py": 10 * ci_sharding.DEFAULT_SECONDS_PER_TEST, "tests/b.py": 50.0}


def test_durations_file_names_real_test_files() -> None:
    weights = ci_sharding.load_durations()
    missing = [p for p in weights if not (BACKEND / p).is_file()]
    # Deleted tests only cost balance, but a mostly stale file means it needs refreshing.
    assert len(missing) < len(weights) // 10, missing[:10]


def _clean_env() -> dict[str, str]:
    """No fixture database: collection must not touch PostgreSQL here."""
    return {
        key: value
        for key, value in os.environ.items()
        if "POSTGRES" not in key
        and not key.endswith("DATABASE_URL")
        and key != "CI"
        and not key.startswith("PYTEST_")
    }


def _collect(*args: str) -> list[str]:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-q",
            "--collect-only",
            "-p",
            "no:cacheprovider",
            *args,
        ],
        cwd=BACKEND,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if "::" in line]


def test_postgres_marker_selects_database_tests_and_leaves_pure_unit_tests() -> None:
    files = [
        "tests/test_fresh_start_purge_postgres.py",  # names PostgreSQL itself
        "tests/test_demo_trade_open_page_retry.py",  # PostgreSQL through a support fixture
        "tests/test_config.py",
        "tests/test_research_ideas.py",  # in-memory SQLite only
    ]
    every = _collect(*files)
    marked = _collect("-m", "postgres", *files)
    assert {n.split("::")[0] for n in marked} == set(files[:2])
    assert {n.split("::")[0] for n in every} == set(files)


def test_shards_together_collect_the_selection_once(tmp_path: Path) -> None:
    files = [
        "tests/test_config.py",
        "tests/test_research_ideas.py",
        "tests/test_backend_ci_scope.py",
        "tests/test_ci_skip_guard.py",
    ]
    whole = _collect(*files)
    parts = [_collect(f"--shard={k}/3", *files) for k in (1, 2, 3)]
    flat = [node for part in parts for node in part]
    assert sorted(flat) == sorted(whole)
    assert len(set(flat)) == len(flat)
    for part in parts:  # a file is never split
        for other in parts:
            if part is not other:
                assert not {n.split("::")[0] for n in part} & {n.split("::")[0] for n in other}


def _report(shard: int, shards: int = 2, **counts: int) -> dict[str, int]:
    base = {
        "shard": shard,
        "shards": shards,
        "collected": 10,
        "selected": 5,
        "exitstatus": 0,
        "passed": 5,
        "failed": 0,
        "error": 0,
        "skipped": 0,
        "xfailed": 0,
        "xpassed": 0,
    }
    return base | counts


def test_gate_accepts_a_complete_clean_run() -> None:
    assert gate.check([_report(1), _report(2)], 2, 1) == []


@pytest.mark.parametrize(
    ("reports", "needle"),
    [
        ([_report(1)], "one report per shard"),
        ([_report(1), _report(1)], "one report per shard"),
        ([_report(1), _report(2, selected=4)], "selected 9 tests in total, collected 10"),
        ([_report(1), _report(2, collected=11)], "collected different suites"),
        ([_report(1), _report(2, failed=1)], "failed/error"),
        ([_report(1), _report(2, error=1)], "failed/error"),
        ([_report(1), _report(2, exitstatus=1)], "failed/error"),
        ([_report(1, skipped=1), _report(2, skipped=1)], "2 tests skipped; the baseline is 1"),
        ([_report(1, shards=3), _report(2)], "split other than 2"),
    ],
)
def test_gate_refuses_a_missing_shard_a_gap_a_failure_or_extra_skips(
    reports: list[dict[str, int]], needle: str
) -> None:
    assert any(needle in problem for problem in gate.check(reports, 2, 1))


def test_gate_command_reads_report_files(tmp_path: Path) -> None:
    paths = []
    for shard in (1, 2):
        path = tmp_path / f"shard-{shard}.json"
        path.write_text(json.dumps(_report(shard)))
        paths.append(str(path))
    assert gate.main(["--shards", "2", "--skip-baseline", "1", *paths]) == 0
    assert gate.main(["--shards", "3", "--skip-baseline", "1", *paths]) == 1
