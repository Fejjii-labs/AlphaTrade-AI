"""Alembic migrations cannot silently delete data.

Every migration under ``src/app/db/migrations/versions`` is parsed with ``ast``
(never imported). Inside ``upgrade()``, and inside the module-level helper
functions it calls, these operations are flagged:

* ``drop_table``, ``drop_column``, ``drop_constraint`` and ``rename_table`` on
  ``op`` or a ``batch_op``;
* SQL strings passed to ``*.execute(...)``, ``*.exec_driver_sql(...)`` or
  ``sa.text(...)`` that contain DROP TABLE, DROP COLUMN, TRUNCATE or DELETE FROM
  (case-insensitive), including strings reached through local or module-level
  names and f-string literal parts.

A flagged migration passes only when the file carries a comment
``# destructive-ok: <reason>`` with a non-empty reason. ``downgrade()`` is not
checked. Migrations that were already on ``main`` when this guard landed are
listed in ``_LEGACY_DESTRUCTIVE_REVISIONS``; that list is frozen and must shrink,
never grow.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

VERSIONS_DIR = Path(__file__).resolve().parents[1] / "src/app/db/migrations/versions"

_DESTRUCTIVE_OPS = frozenset({"drop_table", "drop_column", "drop_constraint", "rename_table"})
_SQL_CALL_ATTRS = frozenset({"execute", "exec_driver_sql"})
_DESTRUCTIVE_SQL = re.compile(
    r"\bDROP\s+TABLE\b|\bDROP\s+COLUMN\b|\bTRUNCATE\b|\bDELETE\s+FROM\b", re.IGNORECASE
)
_MARKER = re.compile(r"^#\s*destructive-ok:(?P<reason>.*)$")

# Frozen: revisions already on main when this guard landed. Do not add to this list;
# new destructive migrations carry a `# destructive-ok: <reason>` comment instead.
_LEGACY_DESTRUCTIVE_REVISIONS: frozenset[str] = frozenset(
    {
        # Drops uq_approvals_proposal_id so one proposal can carry several plan approvals.
        "3e4e11598fa9",
        # Drops and recreates the journal source-event unique constraints with account_id added.
        "a0c1d2e3f4b5",
        # Replaces the channel check; SQLite path copies rows to a temp table, then DROP TABLE.
        "a14autonomouschannel001",
        # Drops the approval_request_id unique constraint so a revoked request can be reissued.
        "a15reissueauth001",
        # Drops and recreates the four risk_policy_versions check constraints.
        "a19riskpolicy004",
        # Drops and recreates trade proposal / plan revision checks for manual demo origin.
        "a6manualdemo001",
        # Drops foreign keys from trade_plan_revisions to retired candidate/setup tables.
        "c9e2b4a1d078",
        # Drops lesson_candidates.category/summary after copying them to the new columns.
        "o5p6q7r8s9t0",
    }
)


@dataclass(frozen=True)
class Finding:
    line: int
    function: str
    detail: str


def _module_functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def _bindings(nodes: list[ast.stmt]) -> dict[str, list[ast.expr]]:
    """Map each simple name to the expressions bound to it in ``nodes``."""
    bound: dict[str, list[ast.expr]] = {}

    def bind(target: ast.expr, value: ast.expr) -> None:
        for name in ast.walk(target):
            if isinstance(name, ast.Name):
                bound.setdefault(name.id, []).append(value)

    for stmt in nodes:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    bind(target, node.value)
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                bind(node.target, node.value)
            elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
                bind(node.target, node.iter)
    return bound


def _strings(
    expr: ast.expr,
    scopes: tuple[dict[str, list[ast.expr]], ...],
    seen: set[int],
) -> Iterator[str]:
    """Yield string literals in ``expr``, following names through ``scopes``."""
    for node in ast.walk(expr):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value
        elif isinstance(node, ast.JoinedStr):
            yield "".join(
                part.value
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
                else "{}"
                for part in node.values
            )
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            for scope in scopes:
                if node.id in scope:
                    for value in scope[node.id]:
                        if id(value) not in seen:
                            seen.add(id(value))
                            yield from _strings(value, scopes, seen)
                    break


def _is_sql_call(func: ast.expr) -> bool:
    if isinstance(func, ast.Attribute):
        return func.attr in _SQL_CALL_ATTRS or func.attr == "text"
    return isinstance(func, ast.Name) and func.id == "text"


def find_destructive_ops(source: str) -> list[Finding]:
    """Return destructive operations reachable from ``upgrade()`` in ``source``."""
    tree = ast.parse(source)
    functions = _module_functions(tree)
    module_scope = _bindings([s for s in tree.body if not isinstance(s, ast.FunctionDef)])
    if "upgrade" not in functions:
        return []

    findings: set[Finding] = set()
    pending = ["upgrade"]
    visited: set[str] = set()
    while pending:
        name = pending.pop()
        if name in visited or name == "downgrade":
            continue
        visited.add(name)
        function = functions[name]
        scopes = (_bindings(function.body), module_scope)
        for node in ast.walk(function):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id in functions:
                pending.append(func.id)
            if isinstance(func, ast.Attribute) and func.attr in _DESTRUCTIVE_OPS:
                findings.add(Finding(node.lineno, name, f"{ast.unparse(func)}()"))
            if _is_sql_call(func):
                args = [*node.args, *(keyword.value for keyword in node.keywords)]
                for arg in args:
                    for text in _strings(arg, scopes, set()):
                        match = _DESTRUCTIVE_SQL.search(text)
                        if match:
                            findings.add(
                                Finding(node.lineno, name, f"SQL {match.group(0).upper()!r}")
                            )
    return sorted(findings, key=lambda finding: (finding.line, finding.detail))


def destructive_ok_reason(source: str) -> str | None:
    """Return the reason of the first non-empty ``# destructive-ok:`` comment."""
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    for token in tokens:
        if token.type == tokenize.COMMENT:
            match = _MARKER.match(token.string)
            if match and match.group("reason").strip():
                return match.group("reason").strip()
    return None


def _revision_id(source: str) -> str:
    for node in ast.parse(source).body:
        target = value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if (
            isinstance(target, ast.Name)
            and target.id == "revision"
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            return value.value
    raise AssertionError("migration has no literal `revision` id")


def _migrations() -> dict[str, tuple[Path, str]]:
    migrations: dict[str, tuple[Path, str]] = {}
    for path in sorted(VERSIONS_DIR.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        migrations[_revision_id(source)] = (path, source)
    return migrations


def _unmarked_destructive_revisions() -> dict[str, list[Finding]]:
    return {
        revision: findings
        for revision, (_path, source) in _migrations().items()
        if (findings := find_destructive_ops(source)) and destructive_ok_reason(source) is None
    }


# --- repository guard ------------------------------------------------------------------


def test_versions_directory_has_migrations() -> None:
    assert len(_migrations()) > 50


def test_no_unmarked_destructive_upgrade() -> None:
    offenders = {
        revision: findings
        for revision, findings in _unmarked_destructive_revisions().items()
        if revision not in _LEGACY_DESTRUCTIVE_REVISIONS
    }
    report = "\n".join(
        f"{_migrations()[revision][0].name}:{finding.line} in {finding.function}(): "
        f"{finding.detail}"
        for revision, findings in sorted(offenders.items())
        for finding in findings
    )
    assert not offenders, (
        "upgrade() can delete data. Add `# destructive-ok: <reason>` to the migration "
        f"if this is intended:\n{report}"
    )


def test_legacy_allowlist_only_holds_existing_revisions_that_still_need_it() -> None:
    migrations = _migrations()
    missing = _LEGACY_DESTRUCTIVE_REVISIONS - migrations.keys()
    assert not missing, f"allowlisted revisions no longer exist: {sorted(missing)}"
    stale = _LEGACY_DESTRUCTIVE_REVISIONS - _unmarked_destructive_revisions().keys()
    assert not stale, f"allowlisted revisions no longer need it, remove them: {sorted(stale)}"


# --- checker unit tests --------------------------------------------------------------


def _migration(upgrade_body: str, *, extra: str = "") -> str:
    return (
        "from alembic import op\nimport sqlalchemy as sa\n\n"
        f"{extra}\n"
        f"def upgrade() -> None:\n{upgrade_body}\n\n"
        "def downgrade() -> None:\n    pass\n"
    )


@pytest.mark.parametrize(
    "body",
    [
        "    op.drop_table('telegram_paper_orders')",
        "    op.drop_column('orders', 'note')",
        "    op.drop_constraint('uq_orders', 'orders')",
        "    op.rename_table('orders', 'old_orders')",
        "    with op.batch_alter_table('orders') as batch_op:\n"
        "        batch_op.drop_column('note')",
    ],
)
def test_checker_flags_destructive_ops(body: str) -> None:
    assert find_destructive_ops(_migration(body))


def test_checker_marker_with_reason_allows_and_empty_reason_does_not() -> None:
    body = "    op.drop_table('legacy')"
    marked = "# destructive-ok: table was empty since 2026-01\n" + _migration(body)
    assert find_destructive_ops(marked)
    assert destructive_ok_reason(marked) == "table was empty since 2026-01"
    assert destructive_ok_reason("# destructive-ok:   \n" + _migration(body)) is None
    assert destructive_ok_reason("x = '# destructive-ok: in a string'\n") is None


@pytest.mark.parametrize(
    "body",
    [
        '    op.execute("DROP TABLE x")',
        '    op.execute(sa.text("truncate   orders"))',
        "    op.get_bind().execute(sa.text(f'delete from {name} where 1=1'))",
        "    for stmt in _STATEMENTS:\n        op.execute(stmt)",
    ],
)
def test_checker_flags_destructive_sql(body: str) -> None:
    extra = "name = 'orders'\n_STATEMENTS = ('SELECT 1', 'ALTER TABLE t DROP COLUMN c')\n"
    assert find_destructive_ops(_migration(body, extra=extra))


def test_checker_follows_helpers_called_from_upgrade() -> None:
    extra = "def _cleanup() -> None:\n    op.drop_table('legacy')\n"
    assert find_destructive_ops(_migration("    _cleanup()", extra=extra))


def test_checker_ignores_create_ops_and_non_destructive_sql() -> None:
    body = (
        "    op.create_table('orders', sa.Column('id', sa.Integer()))\n"
        "    op.add_column('orders', sa.Column('note', sa.Text()))\n"
        "    op.create_index('ix_orders_id', 'orders', ['id'])\n"
        '    op.execute("DROP TRIGGER IF EXISTS t ON orders")\n'
        "    op.execute(\"UPDATE orders SET note = ''\")"
    )
    assert find_destructive_ops(_migration(body)) == []


def test_checker_ignores_downgrade() -> None:
    source = (
        "from alembic import op\n\n"
        "def upgrade() -> None:\n    op.create_table('orders')\n\n"
        "def downgrade() -> None:\n"
        "    op.drop_table('orders')\n"
        '    op.execute("DELETE FROM orders")\n'
    )
    assert find_destructive_ops(source) == []
