"""The skip guard on a full backend run (audit M-14).

``scripts/ci-skip-guard.sh`` guards ``scripts/ci-local.sh --full``; the sharded hosted
``backend-full`` run applies the same rule in ``scripts/ci-shard-gate.py``. Skips above
the baseline fail; the baseline is one unless overridden; a log without a pytest
summary fails.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "ci-skip-guard.sh"


def _run(
    tmp_path: Path, log: str, *args: str, baseline: str | None = None
) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "pytest.log"
    path.write_text(log)
    env = {k: v for k, v in os.environ.items() if k != "CI_FULL_SKIP_BASELINE"}
    if baseline is not None:
        env["CI_FULL_SKIP_BASELINE"] = baseline
    return subprocess.run(
        ["bash", str(GUARD), str(path), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


SUMMARY = "=========== 9100 passed, {skipped} skipped, 3 warnings in 6900.12s (1:55:00) ==========="


def test_the_baseline_skip_passes(tmp_path: Path) -> None:
    result = _run(tmp_path, SUMMARY.format(skipped=1))
    assert result.returncode == 0, result.stderr
    assert "Skipped tests: 1 (baseline 1)" in result.stdout


def test_no_skips_passes(tmp_path: Path) -> None:
    result = _run(tmp_path, "=========== 9100 passed, 3 warnings in 6900.12s (1:55:00) ===========")
    assert result.returncode == 0, result.stderr


def test_more_skips_than_the_baseline_fail(tmp_path: Path) -> None:
    result = _run(tmp_path, SUMMARY.format(skipped=41))
    assert result.returncode == 1
    assert "41 tests skipped; the baseline is 1" in result.stderr


def test_the_baseline_can_be_set_by_argument_or_environment(tmp_path: Path) -> None:
    assert _run(tmp_path, SUMMARY.format(skipped=5), "5").returncode == 0
    assert _run(tmp_path, SUMMARY.format(skipped=6), "5").returncode == 1
    assert _run(tmp_path, SUMMARY.format(skipped=3), baseline="3").returncode == 0
    assert _run(tmp_path, SUMMARY.format(skipped=4), baseline="3").returncode == 1


def test_late_log_lines_after_the_summary_do_not_hide_it(tmp_path: Path) -> None:
    log = SUMMARY.format(skipped=41) + '\n{"event": "late background thread log"}\n'
    assert _run(tmp_path, log).returncode == 1


def test_a_log_without_a_summary_fails(tmp_path: Path) -> None:
    result = _run(tmp_path, "collected 10 items\n")
    assert result.returncode == 1 and "No pytest summary line" in result.stderr


def test_a_bad_baseline_or_unreadable_log_is_a_usage_error(tmp_path: Path) -> None:
    assert _run(tmp_path, SUMMARY.format(skipped=1), "many").returncode == 2
    missing = subprocess.run(
        ["bash", str(GUARD), str(tmp_path / "absent.log")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 2


def test_the_hosted_shards_keep_the_skip_rule_and_mypy_without_new_triggers() -> None:
    """The hosted run is sharded, so the gate job sums the skips over every shard.

    ``scripts/ci-shard-gate.py`` applies the same rule and default baseline as this guard.
    """
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    steps = [step.get("run", "") for step in workflow["jobs"]["backend-full"]["steps"]]
    assert "uv run mypy" in steps
    assert any(run.lstrip().startswith("mark=()") and "--shard-report" in run for run in steps)
    gate_steps = [step.get("run", "") for step in workflow["jobs"]["backend-full-gate"]["steps"]]
    assert any("scripts/ci-shard-gate.py" in run for run in gate_steps)
    gate_script = (ROOT / "scripts" / "ci-shard-gate.py").read_text()
    assert 'os.environ.get("CI_FULL_SKIP_BASELINE", "1")' in gate_script
    assert 'baseline="${2:-${CI_FULL_SKIP_BASELINE:-1}}"' in GUARD.read_text()
    assert set(workflow["jobs"]) == {
        "backend",
        "backend-full",
        "backend-full-gate",
        "deployment-safety",
        "frontend",
        "evaluation",
        "docker-build",
        "e2e-smoke",
    }
    assert workflow[True]["workflow_dispatch"] is not None  # PyYAML reads `on` as True
    assert set(workflow[True]) == {"pull_request", "workflow_dispatch"}


@pytest.mark.parametrize(
    "name", ["ci-local.sh", "ci-skip-guard.sh", "ci-shard-gate.py", "ci-test-durations.py"]
)
def test_the_scripts_are_executable(name: str) -> None:
    assert os.access(ROOT / "scripts" / name, os.X_OK)


def test_coverage_is_opt_in_in_the_local_gate() -> None:
    script = (ROOT / "scripts" / "ci-local.sh").read_text()
    assert 'if [[ "${CI_COVERAGE:-}" == 1 ]]; then' in script
    assert "pytest_run=(uv run --no-sync pytest)" in script  # the default stays plain pytest
    assert "coverage" not in (ROOT / "backend" / "pyproject.toml").read_text()
