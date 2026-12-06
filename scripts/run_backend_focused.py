#!/usr/bin/env python3
"""Development selection only; full release acceptance is a separate CI dispatch."""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
from functools import cache
from pathlib import Path

BASE_TESTS = (
    "tests/test_config.py",
    "tests/test_deployment_safety.py",
    "tests/test_backend_ci_scope.py",
)
SFP_TESTS = (
    "tests/test_sfp_receipt_reuse.py",
    "tests/test_sfp_strategy_brain_runtime.py",
    "tests/test_sfp_detector.py",
    "tests/test_live_evidence_pipeline.py",
    "tests/test_frontier_remediation.py::test_telegram_token_cannot_appear_in_logs_exceptions_or_health",
)
SFP_PATHS = (
    "backend/src/app/strategy_brain/sfp",
    "backend/src/app/strategy_brain/assembly.py",
    "backend/src/app/evidence_pipeline/watcher_port.py",
    "backend/src/app/persistence/public_market_observations.py",
    "backend/tests/test_sfp",
)
# Trading-safety code whose tests do not share its file name (audit H-8): a change
# to any of these runs the whole demo exit, stop and reconciliation set.
DEMO_SAFETY_TESTS = (
    "tests/test_partial_exit_demo.py",
    "tests/test_partial_exit_demo_wiring.py",
    "tests/test_partial_exit_position.py",
    "tests/test_partial_exit_ladder.py",
    "tests/test_ladder_backup_stop.py",
    "tests/test_demo_attached_tpsl_exit.py",
    "tests/test_demo_exit_per_coin.py",
    "tests/test_governed_demo_exit_evidence.py",
    "tests/test_audit_h4_h5.py",
    "tests/test_nested_first_level_ladder.py",
    "tests/test_structure_ladder.py",
    "tests/test_governed_blofin_demo.py",
    "tests/test_db_storage_check.py",
    # Written for the 2026-11 audit fixes; same cause as audit H-8 (no matching name).
    "tests/test_audit_h3_ladder_stop.py",
    "tests/test_backup_stop_race.py",
    "tests/test_demo_day_realized_pnl.py",
    "tests/test_blofin_recorded_responses.py",
)
DEMO_SAFETY_PATHS = (
    "backend/src/app/providers/exchange/governed_blofin",
    "backend/src/app/providers/exchange/blofin_client.py",
    "backend/src/app/providers/exchange/demo_reconciliation.py",
    "backend/src/app/services/partial_exits/",
    "backend/src/app/services/governed_blofin_demo.py",
    "backend/src/app/services/demo_lifecycle_resolution.py",
    "backend/src/app/services/risk/daily_risk_accounting.py",
    "backend/src/app/services/safety_alerts.py",
    "backend/src/app/workers/db_storage_check.py",
)
# The guest demo's sample Telegram messages are written by the live formatters and the
# partial-exit state code; a change there must re-check the committed sample.
GUEST_TELEGRAM_SAMPLE_PATHS = (
    "backend/src/app/services/demo_trade_telegram.py",
    "backend/src/app/services/demo_ladder_telegram.py",
    "backend/src/app/services/candidate_alerts/content.py",
    "backend/src/app/services/partial_exits/",
    "backend/src/app/services/guest_demo_telegram_sample.py",
)
GUEST_TELEGRAM_SAMPLE_TESTS = ("tests/test_guest_demo_telegram_sample.py",)
# The agent, the model router, retrieval, guardrails and prompts (audit H-3). Their
# tests are named after features, not files, so a changed source file selects every
# test that imports it, found by reading the tests' imports. Nothing here is a
# hand-kept list of tests, so a new test is picked up the day it imports the module.
AGENT_SOURCE_PATHS = (
    "backend/src/app/interactive_agent/",
    "backend/src/app/agents/",
    "backend/src/app/agent_capture/",
    "backend/src/app/agent_voice/",
    "backend/src/app/guardrails/",
    "backend/src/app/rag/",
    "backend/src/app/services/model_router.py",
    "backend/src/app/services/model_call_telemetry.py",
    "backend/src/app/services/live_bot_settings.py",
    "backend/src/app/services/trading_profile.py",
    "backend/src/app/services/agent_memory_service.py",
    "backend/src/app/providers/llm.py",
    "backend/src/app/core/prompt_registry.py",
)
# A prompt file or its manifest changed: the registry, hash and version-bump tests.
PROMPT_PATHS = (
    "backend/prompts/",
    "backend/tests/fixtures/prompt",
)
PROMPT_TESTS = (
    "tests/test_prompt_registry.py",
    "tests/test_prompt_version_manifest.py",
    "tests/test_model_call_prompt_hash.py",
)
MIGRATION_TEST_GLOBS = ("test_*migration*.py", "test_*alembic*.py")


def migration_tests(backend: Path) -> list[str]:
    """Every migration and Alembic test module under ``backend/tests``."""
    tests = backend / "tests"
    found = {path for pattern in MIGRATION_TEST_GLOBS for path in tests.rglob(pattern)}
    return sorted(path.relative_to(backend).as_posix() for path in found)


def _module_name(path: str) -> str:
    """``backend/src/app/a/b.py`` -> ``app.a.b``; a package ``__init__`` names the package."""
    parts = Path(path.removeprefix("backend/src/")).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imported_modules(source: str) -> set[str]:
    """Every dotted name a test imports; ``from a import b`` counts ``a`` and ``a.b``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def import_index(backend: Path) -> dict[str, set[str]]:
    """``tests/...py`` -> the dotted names it imports, read once per selection."""
    return {
        test.relative_to(backend).as_posix(): _imported_modules(
            test.read_text(encoding="utf-8", errors="replace")
        )
        for test in sorted((backend / "tests").rglob("test_*.py"))
    }


@cache
def _agent_import_graph(src: Path) -> dict[str, set[str]]:
    """Agent module name -> the dotted names it imports; read once per process."""
    prefixes = tuple(p.removeprefix("backend/src/") for p in AGENT_SOURCE_PATHS)
    graph: dict[str, set[str]] = {}
    for file in src.joinpath("app").rglob("*.py"):
        relative = file.relative_to(src).as_posix()
        if relative.startswith(prefixes):
            graph[_module_name(f"backend/src/{relative}")] = _imported_modules(
                file.read_text(encoding="utf-8", errors="replace")
            )
    return graph


def agent_dependents(backend: Path, module: str) -> set[str]:
    """``module`` plus every agent module that imports it, directly or through another.

    The walk stays inside ``AGENT_SOURCE_PATHS`` so a shared module (config, db) does not
    pull in every test. It lets a helper with no test of its own (``guardrails/apply.py``)
    select the tests of the service that calls it.
    """
    graph = _agent_import_graph(backend / "src")
    found = {module}
    queue = [module]
    while queue:
        current = queue.pop()
        for name, imports in graph.items():
            if name not in found and current in imports:
                found.add(name)
                queue.append(name)
    return found


def importing_tests(index: dict[str, set[str]], module: str, *, package: bool = False) -> list[str]:
    """Test modules that import ``module`` (or, with ``package``, anything inside it)."""
    prefix = module + "."
    return [
        test
        for test, names in index.items()
        if module in names or (package and any(name.startswith(prefix) for name in names))
    ]


def _schema_change(path: str) -> bool:
    """True for the ORM, Alembic tree, Alembic config, or the heads helper."""
    normalized = path.replace("\\", "/")
    if not normalized.startswith("backend/"):
        return False
    if (
        "/db/migrations/" in normalized
        or normalized.endswith("/db/migrations")
        or normalized.endswith("/db/models.py")
    ):
        return True
    return normalized.endswith(
        (
            "/alembic.ini",
            "/db/migrations/env.py",
            "/tests/support/alembic_heads.py",
        )
    )


def select_tests(
    changed: list[str], backend: Path, index: dict[str, set[str]] | None = None
) -> list[str]:
    selected = set(BASE_TESTS)
    schema_changed = False
    for path in changed:
        if _schema_change(path):
            schema_changed = True
        if path.startswith(SFP_PATHS):
            selected.update(SFP_TESTS)
        if path.startswith(DEMO_SAFETY_PATHS):
            selected.update(DEMO_SAFETY_TESTS)
        if path.startswith(GUEST_TELEGRAM_SAMPLE_PATHS):
            selected.update(GUEST_TELEGRAM_SAMPLE_TESTS)
        if path.startswith(PROMPT_PATHS):
            selected.update(PROMPT_TESTS)
        if path.startswith(AGENT_SOURCE_PATHS):
            index = index or import_index(backend)
            if path.endswith(".py"):
                for module in agent_dependents(backend, _module_name(path)):
                    selected.update(importing_tests(index, module))
            else:
                # A prompt or other data file inside an agent package: no module name.
                package = next(p for p in AGENT_SOURCE_PATHS if path.startswith(p))
                if package.endswith("/"):
                    selected.update(
                        importing_tests(index, _module_name(package.rstrip("/")), package=True)
                    )
        candidate = Path(path.removeprefix("backend/"))
        if path.startswith("backend/tests/") and candidate.name.startswith("test_"):
            selected.add(candidate.as_posix())
        if path.startswith("backend/src/app/") and path.endswith(".py"):
            selected.update(
                item.relative_to(backend).as_posix()
                for item in (backend / "tests").glob(f"test_{candidate.stem}*.py")
            )
    if schema_changed:
        selected.update(migration_tests(backend))
    tests = (backend / "tests").resolve()
    return sorted(
        node
        for node in selected
        if (file := backend / node.split("::", 1)[0]).suffix == ".py"
        and file.is_file()
        and file.resolve().is_relative_to(tests)
    )


def changed_paths(root: Path, base: str, head: str, *, worktree: bool = False) -> list[str]:
    if not re.fullmatch(r"[0-9a-f]{40}", head) or (
        base and not re.fullmatch(r"[0-9a-f]{40}", base)
    ):
        raise ValueError("CI base/head must be commit SHAs.")
    if worktree:
        if not base or base == "0" * 40:
            raise ValueError("Working-tree selection requires a base commit.")
        tracked = ["git", "diff", "--name-only", "-z", "--no-renames", base, "--"]
        untracked = ["git", "ls-files", "--others", "--exclude-standard", "-z"]
        return [
            path
            for command in (tracked, untracked)
            for path in subprocess.check_output(command, cwd=root, text=True).split("\0")
            if path
        ]
    if base and base != "0" * 40:
        command = ["git", "diff", "--name-only", "--diff-filter=ACDMR", base, head, "--"]
    else:
        command = ["git", "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-m", head]
    return subprocess.check_output(command, cwd=root, text=True).splitlines()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", required=True)
    parser.add_argument("--worktree", action="store_true")
    parser.add_argument("--list-only", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    selection = select_tests(
        changed_paths(root, args.base, args.head, worktree=args.worktree), root / "backend"
    )
    if not selection:
        raise ValueError("Focused selection must not be empty.")
    message = "Focused backend development checks; full backend release acceptance is pending."
    print(message, flush=True)
    print("\n".join(selection), flush=True)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as output:
            output.write(f"{message}\n\nSelected {len(selection)} test files/nodes.\n")
    if args.list_only:
        return 0
    return subprocess.run(
        ["uv", "run", "pytest", *selection], cwd=root / "backend", check=False
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
