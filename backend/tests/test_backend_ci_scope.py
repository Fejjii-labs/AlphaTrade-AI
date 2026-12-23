"""Development scope cannot replace the explicit complete release acceptance gate."""

import importlib.util
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "backend_ci_scope", ROOT / "scripts/run_backend_focused.py"
)
assert SPEC is not None and SPEC.loader is not None
scope = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scope)


def test_changed_sfp_receipts_include_rolling_reuse_refusals_and_logging():
    selected = scope.select_tests(
        ["backend/src/app/persistence/public_market_observations.py"], ROOT / "backend"
    )
    assert set(scope.SFP_TESTS).issubset(selected)
    assert set(scope.BASE_TESTS).issubset(selected)
    assert len(selected) < 20


def test_changed_tests_and_direct_module_regressions_are_selected():
    selected = scope.select_tests(
        ["backend/tests/test_knowledge_file_import.py", "backend/src/app/core/config.py"],
        ROOT / "backend",
    )
    # Use an existing unrelated test, not only the current SFP regression pack.
    assert "tests/test_knowledge_file_import.py" in selected
    assert "tests/test_config.py" in selected


def test_schema_changes_select_migration_and_alembic_tests():
    backend = ROOT / "backend"
    expected = scope.migration_tests(backend)
    assert "tests/test_alembic_heads_helper.py" in expected
    assert any("migration" in Path(name).name for name in expected)
    for changed in (
        ["backend/src/app/db/models.py"],
        ["backend/src/app/db/migrations/versions/a22papertradeday001_paper_trade_slot_day.py"],
    ):
        selected = scope.select_tests(changed, backend)
        assert set(expected).issubset(selected)
        assert set(scope.BASE_TESTS).issubset(selected)
    unrelated = scope.select_tests(["backend/src/app/core/config.py"], backend)
    assert "tests/test_alembic_heads_helper.py" not in unrelated


def test_alembic_config_and_heads_helper_select_migration_tests():
    backend = ROOT / "backend"
    expected = scope.migration_tests(backend)
    assert "tests/test_alembic_heads_helper.py" in expected
    for changed in (
        ["backend/alembic.ini"],
        ["backend/src/app/db/migrations/env.py"],
        ["backend/tests/support/alembic_heads.py"],
    ):
        selected = scope.select_tests(changed, backend)
        assert set(expected).issubset(selected)
        assert set(scope.BASE_TESTS).issubset(selected)


def test_missing_tests_and_paths_outside_tests_cannot_expand_selection():
    selected = scope.select_tests(
        ["backend/tests/test_deleted.py", "backend/tests/../../test_escape.py", "docs/README.md"],
        ROOT / "backend",
    )
    assert selected == sorted(scope.BASE_TESTS)


@pytest.mark.parametrize("base,head", [("--output=unsafe", "a" * 40), ("", "HEAD;bad")])
def test_invalid_commit_refs_fail_before_invoking_git(base, head):
    with patch.object(scope.subprocess, "check_output") as git, pytest.raises(ValueError):
        scope.changed_paths(ROOT, base, head)
    git.assert_not_called()


@pytest.mark.parametrize("base", ["", "0" * 40, "b" * 40])
def test_commit_diff_uses_fixed_arguments_and_includes_deleted_or_merge_changes(base):
    with patch.object(
        scope.subprocess, "check_output", return_value="backend/src/app/core/config.py\n"
    ) as git:
        assert scope.changed_paths(ROOT, base, "a" * 40) == ["backend/src/app/core/config.py"]
    command = git.call_args.args[0]
    assert git.call_args.kwargs == {"cwd": ROOT, "text": True}
    if base == "b" * 40:
        assert command == [
            "git",
            "diff",
            "--name-only",
            "--diff-filter=ACDMR",
            base,
            "a" * 40,
            "--",
        ]
    else:
        assert "-m" in command and "--root" in command


def test_focused_command_preserves_pytest_failure_and_reports_incomplete_acceptance(
    monkeypatch, tmp_path, capsys
):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr("sys.argv", ["runner", "--head", "a" * 40])
    with (
        patch.object(scope, "changed_paths", return_value=[]),
        patch.object(scope.subprocess, "run") as run,
    ):
        run.return_value.returncode = 1
        assert scope.main() == 1
    assert run.call_args.args[0] == ["uv", "run", "pytest", *sorted(scope.BASE_TESTS)]
    assert run.call_args.kwargs["check"] is False
    assert "full backend release acceptance is pending" in capsys.readouterr().out
    assert "full backend release acceptance is pending" in summary.read_text()


def test_workflow_keeps_quality_evaluation_browser_and_explicit_full_release_gate():
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    trigger = workflow["on"]
    assert set(trigger) == {"pull_request", "workflow_dispatch"}
    full = trigger["workflow_dispatch"]["inputs"]["full_backend"]
    assert full == {
        "description": "Run the complete backend suite for final release acceptance",
        "type": "boolean",
        "required": "true",
        # A dispatch for e2e_smoke alone must not also start the 2 h full suite.
        "default": "false",
    }
    jobs = workflow["jobs"]
    assert set(jobs) == {
        "backend",
        "backend-full",
        "backend-full-gate",
        "frontend",
        "deployment-safety",
        "evaluation",
        "docker-build",
        "e2e-smoke",
    }
    assert "schedule" not in trigger
    assert trigger["pull_request"]["types"] == [
        "opened",
        "synchronize",
        "reopened",
        "ready_for_review",
        "edited",
    ]
    scope_script = (ROOT / ".github/workflows/ci-scope.sh").read_text()
    assert "git diff --name-only --no-renames" in scope_script
    assert "unrelated-label" not in scope_script
    safety_runs = [step.get("run") or "" for step in jobs["deployment-safety"]["steps"]]
    assert any("ci-scope.sh --self-test" in run for run in safety_runs)
    self_test = subprocess.run(
        ["bash", str(ROOT / ".github/workflows/ci-scope.sh"), "--self-test"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert self_test.returncode == 0, self_test.stderr + self_test.stdout
    for case in (
        "ok docs-push",
        "ok edited-title-docs-does-not-skip",
        "ok retarget-draft-code",
        "ok reopened-draft-code",
        "ok ready-draft-flag",
        "ok fork-missing-head",
        "ok draft-lookalike-label",
        "rename-into-docs",
        "labeled-other-does-not-skip",
    ):
        assert case in self_test.stdout
    assert "env -i" in scope_script
    assert "*,run-ci,*" not in scope_script
    assert "edited-not-base" in scope_script
    assert "pull/${CI_SCOPE_PR_NUMBER}/head" in scope_script
    concurrency = workflow["concurrency"]
    assert concurrency == {
        "group": "${{ github.workflow }}-${{ github.event_name == 'pull_request' "
        "&& github.ref || github.run_id }}",
        "cancel-in-progress": "true",
    }
    backend = jobs["backend"]
    steps = {step.get("name"): step for step in backend["steps"]}
    assert "bash .github/workflows/ci-scope.sh" in steps["Decide CI scope"]["run"]
    paths = steps["Select checks by path"]
    # The Full-Backend trailer is local evidence only: no commit message can
    # start the hosted full suite (Rule 11), only workflow_dispatch can.
    run = paths["run"]
    for step in (s for job in jobs.values() for s in job.get("steps", [])):
        script = step.get("run", "")
        assert "Full-Backend" not in script.replace("# The Full-Backend trailer", "")
        assert "trailers" not in script and "git log" not in script
    # full_backend is assigned only from the dispatch input, inside the dispatch branch.
    assert run.count("full_backend=") == 2  # the false default and the dispatch value
    dispatch_branch = run.split('if [[ "$CI_SCOPE_EVENT_NAME" == workflow_dispatch ]]; then', 1)[1]
    assert dispatch_branch.split("else", 1)[0].strip() == 'full_backend="$DISPATCH_FULL"'
    assert "full_backend=true" not in run
    assert paths["env"]["DISPATCH_FULL"] == "${{ inputs.full_backend }}"
    assert backend["outputs"]["full_backend"] == "${{ steps.paths.outputs.full_backend }}"
    assert steps["Ruff check"]["run"] == "uv run ruff check . ../scripts/run_backend_focused.py"
    assert steps["Ruff format"]["run"] == (
        "uv run ruff format --check . ../scripts/run_backend_focused.py"
    )
    # Every backend run reaches PostgreSQL: the focused job has its own service, and the
    # sharded job runs every PostgreSQL-dependent test (or, on a full_backend dispatch,
    # the whole suite). The PostgreSQL run follows the backend path filter, never a trailer.
    assert backend["outputs"]["postgres"] == "${{ steps.paths.outputs.postgres }}"
    assert 'postgres="$backend"' in run
    full_job = jobs["backend-full"]
    assert full_job["needs"] == "backend"
    selected = (
        "always() && !cancelled() && (needs.backend.outputs.full_backend == 'true' "
        "|| needs.backend.outputs.postgres == 'true')"
    )
    assert full_job["if"] == selected
    assert "postgres" in full_job["services"] and "postgres" in backend["services"]
    for job in (backend, full_job):
        assert job["env"]["AT028_POSTGRES_URL"].endswith("@localhost:5432/alphatrade_test")
    assert full_job["env"]["PYTEST_MARK"] == (
        "${{ needs.backend.outputs.full_backend == 'true' && 'all' || 'postgres' }}"
    )
    full_steps = {step.get("name"): step for step in full_job["steps"]}
    acceptance = full_steps["Backend tests (shard)"]
    assert acceptance["shell"] == "bash -eo pipefail {0}"
    assert 'if [[ "$PYTEST_MARK" == postgres ]]; then mark=(-m postgres); fi' in acceptance["run"]
    assert (
        'uv run pytest -o addopts= "${mark[@]}" '
        "--shard=${{ matrix.shard }}/${{ strategy.job-total }} "
        "--shard-report=shard-report.json --timeout=300 --timeout-method=thread "
        "-rfE --durations=50 --junitxml=full-backend-junit.xml | tee full-backend-pytest.log"
    ) in acceptance["run"]
    shards = full_job["strategy"]["matrix"]["shard"]
    assert shards == [str(n) for n in range(1, len(shards) + 1)]
    assert full_job["strategy"]["fail-fast"] == "false"
    gate = jobs["backend-full-gate"]
    assert gate["needs"] == ["backend", "backend-full"]
    assert gate["if"] == selected
    assert gate["env"]["SHARDS"] == str(len(shards))
    gate_run = "\n".join(step.get("run", "") for step in gate["steps"])
    assert 'scripts/ci-shard-gate.py --shards "$SHARDS"' in gate_run
    assert 'test "$SHARD_RESULT" = success' in gate_run
    for job in jobs.values():
        for step in job["steps"]:
            script = step.get("run") or ""
            if "| tee" not in script:
                continue
            assert "pipefail" in (step.get("shell") or ""), step.get("name")
    for name in (
        "Install dependencies",
        "Ruff check",
        "Ruff format",
        "Focused backend development tests",
    ):
        assert steps[name]["if"] == "steps.paths.outputs.backend == 'true'"
    assert "run_backend_focused.py" in steps["Focused backend development tests"]["run"]
    # CI=true (the runner default) makes a PostgreSQL fixture without a URL fail, not skip.
    assert "CI" not in steps["Focused backend development tests"].get("env", {})
    upload = full_steps["Upload full backend pytest artifacts"]
    assert upload["if"] == "always()"
    assert upload["uses"] == "actions/upload-artifact@v4"
    assert upload["with"]["name"] == "full-backend-pytest-${{ matrix.shard }}"
    for name in ("full-backend-junit.xml", "full-backend-pytest.log", "shard-report.json"):
        assert f"backend/{name}" in upload["with"]["path"]
    assert int(backend["timeout-minutes"]) <= 20
    assert int(full_job["timeout-minutes"]) <= 30
    assert int(gate["timeout-minutes"]) <= 10
    assert jobs["evaluation"]["needs"] == "backend"
    for name, output in (
        ("deployment-safety", "deployment"),
        ("frontend", "frontend"),
        ("evaluation", "evaluation"),
        ("docker-build", "docker"),
    ):
        assert f"needs.backend.outputs.{output}" in jobs[name]["if"]
    smoke = jobs["e2e-smoke"]
    assert smoke["if"] == "github.event_name == 'workflow_dispatch' && inputs.e2e_smoke"
    assert smoke["continue-on-error"] == "true"
    for name, job in jobs.items():
        assert int(job["timeout-minutes"]) > 0
        if name != "e2e-smoke":
            assert "continue-on-error" not in job
        assert all("continue-on-error" not in step for step in job["steps"])


def test_ci_scope_self_test_ignores_polluted_environment(tmp_path: Path) -> None:
    script = ROOT / ".github/workflows/ci-scope.sh"
    output = tmp_path / "github_output"
    summary = tmp_path / "github_summary"
    output.write_text("")
    summary.write_text("")
    env = os.environ.copy()
    env.update(
        {
            "CI_SCOPE_EVENT_NAME": "pull_request",
            "CI_SCOPE_PR_ACTION": "labeled",
            "CI_SCOPE_PR_DRAFT": "true",
            "CI_SCOPE_PR_LABEL": "run-ci",
            "CI_SCOPE_PR_LABELS": "run-ci",
            "CI_SCOPE_BASE_SHA": "0" * 40,
            "CI_SCOPE_HEAD_SHA": "a" * 40,
            "CI_SCOPE_PR_NUMBER": "9",
            "CI_SCOPE_BASE_CHANGED": "true",
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
            "GITHUB_ENV": str(tmp_path / "github_env"),
            "GITHUB_PATH": str(tmp_path / "github_path"),
            "GITHUB_WORKSPACE": str(tmp_path),
            "GIT_DIR": str(tmp_path / "not-a-git-dir"),
            "GIT_WORK_TREE": str(tmp_path),
        }
    )
    result = subprocess.run(
        ["bash", str(script), "--self-test"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "ok draft-code" in result.stdout
    assert "ok draft-lookalike-label" in result.stdout
    assert "ci-scope self-test passed" in result.stdout
    assert output.read_text() == ""
    assert summary.read_text() == ""


@pytest.mark.parametrize(
    "changed",
    [
        "backend/src/app/providers/exchange/governed_blofin_exit.py",
        "backend/src/app/providers/exchange/governed_blofin_partial_exits.py",
        "backend/src/app/providers/exchange/blofin_client.py",
        "backend/src/app/services/partial_exits/demo_wiring.py",
        "backend/src/app/services/risk/daily_risk_accounting.py",
    ],
)
def test_trading_safety_code_selects_its_tests_whatever_its_file_name(changed):
    """Audit H-8: these files have no test named after them."""

    selected = scope.select_tests([changed], ROOT / "backend")
    present = {t for t in scope.DEMO_SAFETY_TESTS if (ROOT / "backend" / t).is_file()}
    assert present and present.issubset(selected)
    assert "tests/test_partial_exit_demo.py" in selected


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ("backend/src/app/interactive_agent/memory.py", "tests/test_agent_memory.py"),
        (
            "backend/src/app/interactive_agent/document_suggestion.py",
            "tests/test_agent_document_suggestion.py",
        ),
        ("backend/src/app/services/model_router.py", "tests/test_model_call_prompt_hash.py"),
        ("backend/src/app/services/model_router.py", "tests/test_phase2_model_router.py"),
        ("backend/src/app/guardrails/injection.py", "tests/test_guardrails.py"),
        ("backend/src/app/guardrails/apply.py", "tests/test_agent_graph.py"),
        ("backend/src/app/rag/indexing.py", "tests/test_knowledge_indexing.py"),
        ("backend/src/app/core/prompt_registry.py", "tests/test_prompt_registry.py"),
        ("backend/prompts/agent_memory_proposal.txt", "tests/test_prompt_registry.py"),
        ("backend/prompts/agent_memory_proposal.txt", "tests/test_model_call_prompt_hash.py"),
    ],
)
def test_agent_files_select_the_tests_that_import_them(changed: str, expected: str) -> None:
    """Audit H-3: these files have no test named after them, so file-name matching missed them."""
    selected = scope.select_tests([changed], ROOT / "backend")
    assert expected in selected
    assert set(scope.BASE_TESTS).issubset(selected)


def test_prompt_changes_select_the_version_manifest_test() -> None:
    backend = ROOT / "backend"
    assert (backend / "tests/test_prompt_version_manifest.py").is_file()
    selected = scope.select_tests(["backend/prompts/voice_trade_refusal.txt"], backend)
    assert set(scope.PROMPT_TESTS).issubset(selected)


def test_every_test_importing_an_agent_module_is_selected_when_that_module_changes() -> None:
    backend = ROOT / "backend"
    index = scope.import_index(backend)
    checked = 0
    for path in sorted((backend / "src/app").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if not relative.startswith(scope.AGENT_SOURCE_PATHS):
            continue
        module = scope._module_name(relative)
        importers = {test for test, names in index.items() if module in names}
        assert importers <= set(scope.select_tests([relative], backend, index)), relative
        checked += bool(importers)
    assert checked > 30  # the scan really found the agent's tests


def test_agent_source_paths_exist_and_the_hosted_filter_runs_the_backend_job_for_them() -> None:
    sources = [p.relative_to(ROOT).as_posix() for p in (ROOT / "backend/src").rglob("*.py")]
    for entry in scope.AGENT_SOURCE_PATHS + scope.DEMO_SAFETY_PATHS:
        # A prefix, not always a directory (governed_blofin_*.py): it must match a real file.
        assert any(source.startswith(entry) for source in sources), entry
    for test in scope.DEMO_SAFETY_TESTS:
        assert (ROOT / "backend" / test).is_file(), test
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    steps = {step.get("name"): step for step in workflow["jobs"]["backend"]["steps"]}
    script = steps["Select checks by path"]["run"]
    # Same bash `case` the workflow uses: a `backend/*` arm turns the backend job on.
    arm = next(line for line in script.splitlines() if line.strip().startswith("backend/*)"))
    assert arm.strip().startswith("backend/*)")
    focused = steps["Focused backend development tests"]["run"]
    assert "run_backend_focused.py" in focused


def test_deployment_safety_job_checks_out_the_history_the_migration_check_compares() -> None:
    """The migration safety check runs `git merge-base` with the PR base; depth 1 lacks it."""
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    checkout = next(
        step
        for step in workflow["jobs"]["deployment-safety"]["steps"]
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout.get("with", {}).get("fetch-depth") == "0"
    safety_runs = [step.get("run") or "" for step in workflow["jobs"]["deployment-safety"]["steps"]]
    assert any("check_migration_safety.py --base" in run for run in safety_runs)


def test_full_backend_job_checks_out_the_history_the_rollback_test_archives() -> None:
    """Audit H-4: test_pr237 runs `git archive` on three old commits; depth 1 lacks them."""
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    checkout = next(
        step
        for step in workflow["jobs"]["backend-full"]["steps"]
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout.get("with", {}).get("fetch-depth") == "0"
    rollback = (ROOT / "backend/tests/test_pr237_migration_aware_rollback.py").read_text()
    for sha in ("BASELINE", "ROLLBACK_BASE", "REVIEWED_BASE"):
        assert f"{sha} = " in rollback


@pytest.mark.parametrize(
    "changed",
    [
        "backend/src/app/services/demo_trade_telegram.py",
        "backend/src/app/services/demo_ladder_telegram.py",
        "backend/src/app/candidate_alerts/content.py",
        "backend/src/app/services/partial_exits/position.py",
        "backend/src/app/services/guest_demo_telegram_sample.py",
    ],
)
def test_telegram_formatters_select_the_guest_demo_sample_test(changed):
    for path in scope.GUEST_TELEGRAM_SAMPLE_PATHS:
        if not path.endswith("/"):
            assert (ROOT / path).is_file(), path
    assert "tests/test_guest_demo_telegram_sample.py" in scope.select_tests(
        [changed], ROOT / "backend"
    )
