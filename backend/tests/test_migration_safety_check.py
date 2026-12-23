"""Migration safety check for deploys (audit #7, O8-03 / O8-04).

``scripts/check_migration_safety.py`` fails when:

* Alembic has zero or several heads, or the revision graph is broken (a
  ``down_revision`` that does not exist, a cycle, an unreachable revision);
* a revision has no ``downgrade()``;
* a migration added or changed since ``--base`` runs destructive or
  contract-phase DDL in ``upgrade()`` (DROP TABLE / DROP COLUMN, ``alter_column``
  with ``type_``, raw ``ALTER COLUMN ... TYPE``) or builds an index without
  ``CONCURRENTLY`` on PostgreSQL, unless the file carries
  ``# migration-approved: <reason>`` (or the existing ``# destructive-ok:``).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
SCRIPT = ROOT / "scripts" / "check_migration_safety.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_migration_safety", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _migration(
    revision: str,
    down: str | tuple[str, ...] | None,
    upgrade: str = "    pass",
    downgrade: str | None = "    pass",
    header: str = "",
) -> str:
    text = (
        f"{header}from alembic import op\nimport sqlalchemy as sa\n\n"
        f"revision: str = {revision!r}\n"
        f"down_revision = {down!r}\n\n"
        f"def upgrade() -> None:\n{upgrade}\n\n"
    )
    if downgrade is not None:
        text += f"def downgrade() -> None:\n{downgrade}\n"
    return text


def _write(directory: Path, name: str, source: str) -> Path:
    path = directory / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    return path


# --- repository ------------------------------------------------------------------------


def test_script_exists_and_repository_graph_is_sound() -> None:
    assert SCRIPT.is_file()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--graph-only"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 head" in result.stdout


# --- graph -----------------------------------------------------------------------------


def test_linear_graph_with_merge_has_one_head(tmp_path: Path) -> None:
    mod = _load()
    _write(tmp_path, "a", _migration("a", None))
    _write(tmp_path, "b", _migration("b", "a"))
    _write(tmp_path, "c", _migration("c", "a"))
    _write(tmp_path, "m", _migration("m", ("b", "c")))
    graph = mod.load_graph(tmp_path)
    assert mod.graph_problems(graph) == []
    assert graph.heads == ["m"]


def test_multiple_heads_are_reported(tmp_path: Path) -> None:
    mod = _load()
    _write(tmp_path, "a", _migration("a", None))
    _write(tmp_path, "b", _migration("b", "a"))
    _write(tmp_path, "c", _migration("c", "a"))
    problems = mod.graph_problems(mod.load_graph(tmp_path))
    assert any("2 heads" in p for p in problems), problems


def test_missing_parent_is_reported(tmp_path: Path) -> None:
    mod = _load()
    _write(tmp_path, "a", _migration("a", None))
    _write(tmp_path, "b", _migration("b", "ghost"))
    problems = mod.graph_problems(mod.load_graph(tmp_path))
    assert any("ghost" in p for p in problems), problems


def test_duplicate_revision_is_reported(tmp_path: Path) -> None:
    mod = _load()
    _write(tmp_path, "a", _migration("a", None))
    _write(tmp_path, "a_copy", _migration("a", None))
    problems = mod.graph_problems(mod.load_graph(tmp_path))
    assert any("duplicate" in p for p in problems), problems


def test_missing_downgrade_is_reported(tmp_path: Path) -> None:
    mod = _load()
    _write(tmp_path, "a", _migration("a", None))
    _write(tmp_path, "b", _migration("b", "a", downgrade=None))
    problems = mod.graph_problems(mod.load_graph(tmp_path))
    assert any("downgrade" in p and "b" in p for p in problems), problems


# --- risky DDL -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("upgrade", "needle"),
    [
        ("    op.drop_table('legacy')", "drop_table"),
        ("    op.drop_column('orders', 'note')", "drop_column"),
        (
            "    with op.batch_alter_table('orders') as batch_op:\n"
            "        batch_op.drop_column('n')",
            "drop_column",
        ),
        ('    op.execute("ALTER TABLE orders DROP COLUMN note")', "DROP COLUMN"),
        ("    op.alter_column('orders', 'qty', type_=sa.BigInteger())", "alter_column(type_)"),
        ('    op.execute("ALTER TABLE orders ALTER COLUMN qty TYPE bigint")', "ALTER COLUMN"),
        ("    op.create_index('ix_orders_qty', 'orders', ['qty'])", "non-concurrent create_index"),
        ('    op.execute("CREATE INDEX ix_o ON orders (qty)")', "non-concurrent CREATE INDEX"),
        (
            '    op.execute("CREATE UNIQUE INDEX CONCURRENTLY ix_o ON orders (qty)")',
            "outside autocommit_block",
        ),
    ],
)
def test_risky_upgrade_operations_are_flagged(upgrade: str, needle: str) -> None:
    mod = _load()
    findings = mod.risky_upgrade_findings(_migration("b", "a", upgrade=upgrade))
    assert any(needle in f.detail for f in findings), findings


@pytest.mark.parametrize(
    "upgrade",
    [
        "    op.create_table('orders', sa.Column('id', sa.Integer()))",
        "    op.add_column('orders', sa.Column('note', sa.Text(), nullable=True))",
        "    op.alter_column('orders', 'note', nullable=True)",
        "    op.create_index('ix_new', 'orders', ['id'])\n",
        (
            "    with op.get_context().autocommit_block():\n"
            "        op.create_index('ix_o', 'orders', ['qty'], postgresql_concurrently=True)"
        ),
    ],
)
def test_expand_operations_pass(upgrade: str) -> None:
    mod = _load()
    source = _migration("b", "a", upgrade=upgrade)
    findings = mod.risky_upgrade_findings(source)
    if "op.create_table('orders'" in upgrade:
        # An index on a table created in the same migration locks nothing that exists.
        assert findings == []
    elif "op.create_index('ix_new'" in upgrade:
        assert findings  # existing table: must be CONCURRENTLY or approved
    else:
        assert findings == [], findings


def test_concurrent_create_index_in_sql_inside_autocommit_block_passes() -> None:
    mod = _load()
    upgrade = (
        "    with op.get_context().autocommit_block():\n"
        '        op.execute("CREATE INDEX CONCURRENTLY ix_o ON orders (qty)")'
    )
    assert mod.risky_upgrade_findings(_migration("b", "a", upgrade=upgrade)) == []


def test_risky_downgrade_is_not_flagged() -> None:
    mod = _load()
    source = _migration("b", "a", downgrade="    op.drop_table('orders')")
    assert mod.risky_upgrade_findings(source) == []


def test_helper_called_from_upgrade_is_scanned() -> None:
    mod = _load()
    source = _migration("b", "a", upgrade="    _swap()").replace(
        "def upgrade", "def _swap() -> None:\n    op.drop_column('t', 'c')\n\n\ndef upgrade", 1
    )
    assert mod.risky_upgrade_findings(source)


def test_approval_marker_needs_a_reason() -> None:
    mod = _load()
    assert mod.approval_reason("# migration-approved: contract phase, PR #800\n") == (
        "contract phase, PR #800"
    )
    assert mod.approval_reason("# destructive-ok: table empty since 2026-01\n") == (
        "table empty since 2026-01"
    )
    assert mod.approval_reason("# migration-approved:   \n") is None
    assert mod.approval_reason("x = '# migration-approved: in string'\n") is None


def test_cli_checks_only_migrations_changed_since_base(tmp_path: Path) -> None:
    mod = _load()
    versions = tmp_path / "versions"
    versions.mkdir()
    _write(versions, "a", _migration("a", None, upgrade="    op.drop_table('old')"))
    risky = _write(versions, "b", _migration("b", "a", upgrade="    op.drop_column('t', 'c')"))
    # 'a' is not in the changed set, so its legacy DROP TABLE is ignored.
    assert mod.main(["--versions-dir", str(versions), "--changed", risky.name]) == 1
    risky.write_text(
        "# migration-approved: column unused since expand in PR #1\n" + risky.read_text(),
        encoding="utf-8",
    )
    assert mod.main(["--versions-dir", str(versions), "--changed", risky.name]) == 0
    assert mod.main(["--versions-dir", str(versions), "--changed"]) == 0
