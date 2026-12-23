#!/usr/bin/env python3
"""Deterministic Alembic migration safety check (audit #7, O8-03 / O8-04).

Read-only; parses migration files with ``ast`` and never imports them or opens a
database. Standard library only, so CI can run it with plain ``python3``.

Graph integrity (every run):
  * exactly one Alembic head;
  * every ``down_revision`` exists, revision ids are unique, no cycles, and every
    revision is reachable from the head;
  * every revision defines ``downgrade()``.

Expand-contract guard (migrations added or modified since ``--base``, default
``origin/main``; ``--changed`` lists files explicitly):
  * DROP TABLE / DROP COLUMN (``op``/``batch_op`` calls or raw SQL);
  * ``alter_column(..., type_=...)`` or raw ``ALTER COLUMN ... TYPE``;
  * ``create_index`` / ``CREATE [UNIQUE] INDEX`` without CONCURRENTLY on a table
    that the same migration does not create (a blocking SHARE lock on writes);
  * CONCURRENTLY outside ``op.get_context().autocommit_block()`` (PostgreSQL
    refuses it inside a transaction, so the deploy migration would fail).
  A flagged migration passes only with a comment ``# migration-approved: <reason>``
  (or the existing ``# destructive-ok: <reason>``) reviewed in the PR.

Usage (repo root):
  python3 scripts/check_migration_safety.py [--base origin/main] [--graph-only]
Exit codes: 0 ok, 1 safety problem, 2 usage / git error.
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import subprocess
import sys
import tokenize
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VERSIONS = ROOT / "backend/src/app/db/migrations/versions"
VERSIONS_REL = "backend/src/app/db/migrations/versions"

_DROP_OPS = frozenset({"drop_table", "drop_column"})
_SQL_CALLS = frozenset({"execute", "exec_driver_sql", "text"})
_DROP_SQL = re.compile(r"\bDROP\s+(TABLE|COLUMN)\b", re.IGNORECASE)
_ALTER_TYPE_SQL = re.compile(
    r"\bALTER\s+(?:COLUMN\s+)?\"?[\w]+\"?\s+(?:SET\s+DATA\s+)?TYPE\b", re.IGNORECASE
)
_CREATE_INDEX_SQL = re.compile(
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+(CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
    r"(?:\"?\w+\"?\.)?\"?(\w+)\"?\s+ON\s+(?:ONLY\s+)?(?:\"?\w+\"?\.)?\"?(\w+)\"?",
    re.IGNORECASE,
)
_MARKER = re.compile(r"^#\s*(?:migration-approved|destructive-ok):(?P<reason>.*)$")


@dataclass(frozen=True)
class Finding:
    line: int
    detail: str


@dataclass
class Revision:
    revision: str
    down: tuple[str, ...]
    path: Path
    has_downgrade: bool


@dataclass
class Graph:
    revisions: dict[str, Revision] = field(default_factory=dict)
    duplicates: list[str] = field(default_factory=list)
    heads: list[str] = field(default_factory=list)


# --- parsing ---------------------------------------------------------------------------


def _literal_assignment(tree: ast.Module, name: str) -> object:
    for node in tree.body:
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and target.id == name and value is not None:
            try:
                return ast.literal_eval(value)
            except ValueError:
                return None
    return None


def _as_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)
    return ()


def load_graph(versions_dir: Path) -> Graph:
    graph = Graph()
    parents: set[str] = set()
    for path in sorted(versions_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        revision = _literal_assignment(tree, "revision")
        if not isinstance(revision, str):
            graph.duplicates.append(f"{path.name}: no literal `revision` id")
            continue
        if revision in graph.revisions:
            graph.duplicates.append(
                f"duplicate revision id {revision}: {graph.revisions[revision].path.name}"
                f" and {path.name}"
            )
            continue
        down = _as_tuple(_literal_assignment(tree, "down_revision"))
        has_downgrade = any(
            isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == "downgrade"
            for n in tree.body
        )
        graph.revisions[revision] = Revision(revision, down, path, has_downgrade)
        parents.update(down)
    graph.heads = sorted(r for r in graph.revisions if r not in parents)
    return graph


def graph_problems(graph: Graph) -> list[str]:
    problems: list[str] = list(graph.duplicates)
    if not graph.revisions:
        return [*problems, "no migrations found"]
    if len(graph.heads) != 1:
        problems.append(
            f"expected exactly 1 head, found {len(graph.heads)} heads: {graph.heads}"
            " (merge the branches with an Alembic merge revision)"
        )
    for rev in graph.revisions.values():
        for parent in rev.down:
            if parent not in graph.revisions:
                problems.append(f"{rev.revision}: down_revision {parent!r} does not exist")
        if not rev.has_downgrade:
            problems.append(f"{rev.revision} ({rev.path.name}): no downgrade() function")

    # Reachability from the heads, with cycle detection (DFS colours).
    colour: dict[str, int] = {}

    def visit(node: str, stack: tuple[str, ...]) -> None:
        state = colour.get(node, 0)
        if state == 1:
            problems.append("cycle in revision graph: " + " -> ".join((*stack, node)))
            return
        if state == 2:
            return
        colour[node] = 1
        for parent in graph.revisions[node].down:
            if parent in graph.revisions:
                visit(parent, (*stack, node))
        colour[node] = 2

    for head in graph.heads:
        visit(head, ())
    unreachable = sorted(r for r in graph.revisions if colour.get(r, 0) == 0)
    if unreachable and len(graph.heads) >= 1:
        problems.append(f"revisions not reachable from any head: {unreachable}")
    return problems


# --- risky DDL -------------------------------------------------------------------------


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}


def _string_bindings(tree: ast.Module) -> dict[str, list[ast.expr]]:
    bound: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bound.setdefault(target.id, []).append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            bound.setdefault(node.target.id, []).append(node.value)
    return bound


def _strings(expr: ast.expr, bound: dict[str, list[ast.expr]], seen: set[int]) -> Iterator[str]:
    for node in ast.walk(expr):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value
        elif isinstance(node, ast.JoinedStr):
            yield "".join(
                p.value if isinstance(p, ast.Constant) and isinstance(p.value, str) else "{}"
                for p in node.values
            )
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            for value in bound.get(node.id, []):
                if id(value) not in seen:
                    seen.add(id(value))
                    yield from _strings(value, bound, seen)


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


_NAME_BINDINGS: dict[str, list[ast.expr]] = {}


def _resolve_str(expr: ast.expr | None) -> str | None:
    """Literal string, or the single literal bound to a module-level name."""
    if isinstance(expr, ast.Constant):
        return expr.value if isinstance(expr.value, str) else None
    if isinstance(expr, ast.Name):
        values = {
            v.value
            for v in _NAME_BINDINGS.get(expr.id, [])
            if isinstance(v, ast.Constant) and isinstance(v.value, str)
        }
        if len(values) == 1:
            return values.pop()
    return None


def _first_str_arg(call: ast.Call, index: int) -> str | None:
    if len(call.args) > index:
        return _resolve_str(call.args[index])
    return None


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _is_true(expr: ast.expr | None) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is True


def _is_autocommit_block(node: ast.With | ast.AsyncWith) -> bool:
    return any(
        isinstance(item.context_expr, ast.Call)
        and _call_name(item.context_expr.func) == "autocommit_block"
        for item in node.items
    )


def _upgrade_calls(
    tree: ast.Module,
) -> Iterator[tuple[ast.Call, bool]]:
    """Calls reachable from ``upgrade()`` (and module helpers it calls), with autocommit flag."""
    functions = _functions(tree)
    if "upgrade" not in functions:
        return
    pending = ["upgrade"]
    visited: set[str] = set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)

        def walk(node: ast.AST, autocommit: bool) -> Iterator[tuple[ast.Call, bool]]:
            if isinstance(node, ast.With | ast.AsyncWith) and _is_autocommit_block(node):
                autocommit = True
            if isinstance(node, ast.Call):
                yield node, autocommit
            for child in ast.iter_child_nodes(node):
                yield from walk(child, autocommit)

        for call, autocommit in walk(functions[name], False):
            if isinstance(call.func, ast.Name) and call.func.id in functions:
                pending.append(call.func.id)
            yield call, autocommit


def risky_upgrade_findings(source: str) -> list[Finding]:
    tree = ast.parse(source)
    bound = _string_bindings(tree)
    _NAME_BINDINGS.clear()
    _NAME_BINDINGS.update(bound)
    calls = list(_upgrade_calls(tree))
    created_tables = {
        table
        for call, _ in calls
        if _call_name(call.func) == "create_table" and (table := _first_str_arg(call, 0))
    }
    findings: set[Finding] = set()
    for call, autocommit in calls:
        name = _call_name(call.func)
        if isinstance(call.func, ast.Attribute) and name in _DROP_OPS:
            findings.add(Finding(call.lineno, f"{ast.unparse(call.func)}()"))
        elif isinstance(call.func, ast.Attribute) and name == "alter_column":
            if _kw(call, "type_") is not None:
                findings.add(Finding(call.lineno, "alter_column(type_) changes a column type"))
        elif isinstance(call.func, ast.Attribute) and name == "create_index":
            table = _first_str_arg(call, 1) or _resolve_str(_kw(call, "table_name"))
            concurrent = _is_true(_kw(call, "postgresql_concurrently"))
            if concurrent and not autocommit:
                findings.add(
                    Finding(call.lineno, "CONCURRENTLY create_index outside autocommit_block")
                )
            elif not concurrent and table not in created_tables:
                findings.add(
                    Finding(
                        call.lineno,
                        f"non-concurrent create_index on existing table {table or '?'}",
                    )
                )
        if name in _SQL_CALLS:
            for arg in [*call.args, *(k.value for k in call.keywords)]:
                for sql in _strings(arg, bound, set()):
                    for match in _DROP_SQL.finditer(sql):
                        findings.add(Finding(call.lineno, f"SQL DROP {match.group(1).upper()}"))
                    if _ALTER_TYPE_SQL.search(sql) and re.search(
                        r"\bALTER\s+COLUMN\b|\bALTER\s+\"?\w+\"?\s+(SET\s+DATA\s+)?TYPE\b",
                        sql,
                        re.IGNORECASE,
                    ):
                        findings.add(Finding(call.lineno, "SQL ALTER COLUMN ... TYPE"))
                    for match in _CREATE_INDEX_SQL.finditer(sql):
                        concurrent = bool(match.group(1))
                        table = match.group(3)
                        if concurrent and not autocommit:
                            findings.add(
                                Finding(
                                    call.lineno,
                                    "CONCURRENTLY CREATE INDEX outside autocommit_block",
                                )
                            )
                        elif not concurrent and table not in created_tables:
                            findings.add(
                                Finding(
                                    call.lineno,
                                    f"non-concurrent CREATE INDEX on existing table {table}",
                                )
                            )
    return sorted(findings, key=lambda f: (f.line, f.detail))


def approval_reason(source: str) -> str | None:
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT:
                match = _MARKER.match(token.string)
                if match and match.group("reason").strip():
                    return match.group("reason").strip()
    except tokenize.TokenError:
        return None
    return None


# --- changed files ---------------------------------------------------------------------


def changed_migrations(base: str, root: Path = ROOT) -> list[str]:
    """Migration file names added/modified/renamed since the merge base with ``base``."""
    merge_base = subprocess.run(
        ["git", "merge-base", base, "HEAD"], cwd=root, capture_output=True, text=True, check=False
    )
    if merge_base.returncode != 0:
        raise RuntimeError(f"cannot find merge base with {base!r}: {merge_base.stderr.strip()}")
    names: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", "--diff-filter=AMR", merge_base.stdout.strip(), "--"],
        ["git", "ls-files", "--others", "--exclude-standard", "--"],
    ):
        out = subprocess.run(
            [*args, VERSIONS_REL], cwd=root, capture_output=True, text=True, check=True
        )
        names.update(
            Path(line).name for line in out.stdout.splitlines() if line.strip().endswith(".py")
        )
    return sorted(names)


# --- CLI -------------------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--versions-dir", type=Path, default=DEFAULT_VERSIONS)
    parser.add_argument("--base", default="origin/main", help="git ref to compare against")
    parser.add_argument(
        "--changed",
        nargs="*",
        default=None,
        help="migration file names to scan instead of asking git",
    )
    parser.add_argument("--graph-only", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)

    versions: Path = args.versions_dir
    if not versions.is_dir():
        print(f"migration safety: versions dir not found: {versions}", file=sys.stderr)
        return 2
    graph = load_graph(versions)
    problems = graph_problems(graph)
    head_note = f"{len(graph.heads)} head" + ("" if len(graph.heads) == 1 else "s")
    print(f"migration graph: {len(graph.revisions)} revisions, {head_note}: {graph.heads}")

    flagged: list[str] = []
    if not args.graph_only:
        if args.changed is not None:
            changed = sorted(Path(c).name for c in args.changed)
        else:
            try:
                changed = changed_migrations(args.base)
            except (RuntimeError, subprocess.CalledProcessError) as exc:
                print(f"migration safety: {exc}", file=sys.stderr)
                return 2
        by_name = {rev.path.name: rev for rev in graph.revisions.values()}
        scanned = 0
        for name in changed:
            rev = by_name.get(name)
            if rev is None:
                continue  # deleted or renamed away
            scanned += 1
            source = rev.path.read_text(encoding="utf-8")
            findings = risky_upgrade_findings(source)
            if not findings:
                continue
            reason = approval_reason(source)
            label = f"approved ({reason})" if reason else "NOT APPROVED"
            for finding in findings:
                print(f"  {name}:{finding.line}: {finding.detail} [{label}]")
            if reason is None:
                flagged.append(name)
        print(f"expand-contract guard: scanned {scanned} changed migration(s): {changed}")

    for problem in problems:
        print(f"  graph: {problem}")
    if problems or flagged:
        if flagged:
            print(
                "migration safety: FAILED. Use expand-contract (add nullable columns/tables,"
                " backfill, drop in a later release), build indexes CONCURRENTLY inside"
                " op.get_context().autocommit_block(), or add"
                " `# migration-approved: <reason>` after review."
            )
        if problems:
            print("migration safety: FAILED (graph).")
        return 1
    print("migration safety: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
