"""Every table must have exactly one fresh-start purge disposition, with a reason.

Runs in the focused CI job (no database): the file name matches the migration test
glob, so any change under ``db/migrations`` or ``db/models.py`` selects it. The
tables come from the SQLAlchemy metadata and from a static walk of the Alembic
chain to its single head. A Postgres test (full gate) upgrades a clean schema to
head and checks the live tables and foreign keys the same way the script does.

Fixing a failure: add the table to exactly one of ``PURGE_TABLES``, ``KEEP_TABLES``,
``CARRY_TABLES`` or ``SANITIZE_TABLES`` in ``backend/scripts/fresh_start_purge.py``
with a one-line reason.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import pkgutil
import re
import sys
from pathlib import Path
from uuid import uuid4

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fresh_start_purge.py"
_spec = importlib.util.spec_from_file_location("fresh_start_purge_cls", SCRIPT)
assert _spec and _spec.loader
purge = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = purge  # dataclasses resolve annotations through it
_spec.loader.exec_module(purge)

VERSIONS = Path(__file__).resolve().parents[1] / "src" / "app" / "db" / "migrations" / "versions"
HOW_TO_FIX = (
    "Classify it in backend/scripts/fresh_start_purge.py: add it to exactly one of "
    "PURGE_TABLES, KEEP_TABLES, CARRY_TABLES or SANITIZE_TABLES with a one-line reason."
)

# ``op.create_table(<name>)`` calls whose table name is neither a literal nor a module
# constant (a loop over a local list). Name the tables here when you add such a call.
UNRESOLVED_CREATE_TABLE: dict[str, frozenset[str]] = {
    "a8agentcapture001": frozenset({"agent_saved_entries", "agent_capture_sources"}),
}

_CREATE_SQL = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(\w+)\"?", re.I)
_DROP_SQL = re.compile(r"DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?\"?(\w+)\"?", re.I)


def _metadata_tables() -> set[str]:
    import app.db as db_pkg

    for mod in pkgutil.iter_modules(db_pkg.__path__):
        if mod.name not in {"migrations", "session"}:
            importlib.import_module(f"app.db.{mod.name}")
    from app.db.base import Base

    return set(Base.metadata.tables)


def _module_constants(tree: ast.Module) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in tree.body:
        target = (
            node.targets[0]
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            else node.target
            if isinstance(node, ast.AnnAssign)
            else None
        )
        value = getattr(node, "value", None)
        if (
            isinstance(target, ast.Name)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            found[target.id] = value.value
    return found


def _name_of(arg: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.Name):
        return constants.get(arg.id)
    return None


def _revision_of(tree: ast.Module) -> tuple[str, tuple[str, ...]]:
    values: dict[str, object] = {}
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id in {"revision", "down_revision"}:
            values[target.id] = ast.literal_eval(node.value)  # type: ignore[arg-type]
    down = values.get("down_revision")
    parents = down if isinstance(down, tuple) else () if down is None else (down,)
    return str(values["revision"]), tuple(str(p) for p in parents)


def migration_tables_at_head() -> tuple[set[str], list[str]]:
    """(tables the chain creates at its single head, problems reading it)."""

    revisions: dict[str, tuple[tuple[str, ...], ast.Module]] = {}
    for path in VERSIONS.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        revision, parents = _revision_of(tree)
        revisions[revision] = (parents, tree)
    parents_of = {rev: parents for rev, (parents, _) in revisions.items()}
    has_child = {p for parents in parents_of.values() for p in parents}
    heads = [rev for rev in revisions if rev not in has_child]
    problems: list[str] = [] if len(heads) == 1 else [f"expected one Alembic head: {heads}"]
    order: list[str] = []

    def visit(rev: str) -> None:
        if rev in order:
            return
        for parent in parents_of[rev]:
            visit(parent)
        order.append(rev)

    for head in heads:
        visit(head)
    tables: set[str] = set()
    for rev in order:
        tree = revisions[rev][1]
        constants = _module_constants(tree)
        upgrade = next(
            (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "upgrade"),
            None,
        )
        if upgrade is None:
            continue

        for node in ast.walk(upgrade):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                attr, args = node.func.attr, node.args
                if attr == "create_table" and args:
                    name = _name_of(args[0], constants)
                    if name is not None:
                        tables.add(name)
                    elif rev in UNRESOLVED_CREATE_TABLE:
                        tables |= UNRESOLVED_CREATE_TABLE[rev]
                    else:
                        problems.append(
                            f"{rev}: cannot read the table name of {ast.unparse(node)[:60]}; "
                            "add it to UNRESOLVED_CREATE_TABLE"
                        )
                elif attr == "drop_table" and args and (name := _name_of(args[0], constants)):
                    tables.discard(name)
                elif attr == "rename_table" and len(args) == 2:
                    old, new = _name_of(args[0], constants), _name_of(args[1], constants)
                    if old and new:
                        tables.discard(old)
                        tables.add(new)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                tables.update(m.group(1) for m in _CREATE_SQL.finditer(node.value))
                tables.difference_update(m.group(1) for m in _DROP_SQL.finditer(node.value))
    return tables, problems


def _classification_problems(tables: set[str]) -> list[str]:
    problems: list[str] = []
    for table in sorted(tables):
        found = purge.dispositions_of(table)
        if not found:
            problems.append(f"table {table!r} is unclassified. {HOW_TO_FIX}")
        elif len(found) > 1:
            problems.append(
                f"table {table!r} is in {len(found)} dispositions ({', '.join(found)}); "
                "keep exactly one."
            )
    return problems


def test_every_metadata_and_migration_table_has_exactly_one_disposition() -> None:
    migrated, problems = migration_tables_at_head()
    assert problems == []
    tables = _metadata_tables() | migrated | {"alembic_version"}
    problems = _classification_problems(tables)
    assert problems == [], "\n".join(problems)


def test_migrations_at_head_and_metadata_agree() -> None:
    migrated, _ = migration_tables_at_head()
    metadata = _metadata_tables()
    assert migrated - metadata == set(), "tables created by migrations but not in the ORM"
    assert metadata - migrated == set(), "ORM tables no migration creates"


def test_every_disposition_has_a_one_line_reason_and_no_stale_entry() -> None:
    known = _metadata_tables() | {"alembic_version"}
    for disposition, tables in purge.DISPOSITIONS.items():
        for table, reason in tables.items():
            assert reason.strip() and "\n" not in reason, (disposition, table)
            assert table in known, f"{disposition} lists {table!r}, which no longer exists"


def test_the_checker_reports_unclassified_and_double_classified_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(purge.DISPOSITIONS, "KEEP", dict(purge.KEEP_TABLES, orders="oops"))
    problems = _classification_problems({"brand_new_table", "orders"})
    assert problems[0].startswith("table 'brand_new_table' is unclassified. Classify it in")
    assert "table 'orders' is in 2 dispositions (PURGE, KEEP)" in problems[1]


def test_documented_soft_references_name_kept_and_purged_tables() -> None:
    for ref in purge.SOFT_REFERENCES:
        assert purge.dispositions_of(ref.table) in (["KEEP"], ["CARRY"], ["SANITIZE"]), ref
        first_target = ref.target.split(",")[0].strip()
        assert purge.dispositions_of(first_target) == ["PURGE"], ref


# ---------------------------------------------------------------- Postgres: real head


def test_migrated_head_schema_passes_the_purge_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.support.postgres_persistence import POSTGRES_URL, postgres_available

    if not postgres_available():
        pytest.skip("Set PHASE1_POSTGRES_URL or AT028_POSTGRES_URL to a disposable PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, make_url, text
    from sqlalchemy.pool import NullPool

    admin = create_engine(POSTGRES_URL, poolclass=NullPool, future=True)
    schema = "purge_cls_" + uuid4().hex
    isolated = make_url(POSTGRES_URL).update_query_dict({"options": f"-csearch_path={schema}"})
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", isolated.render_as_string(hide_password=False))
    config = Config()
    config.set_main_option("script_location", str(VERSIONS.parent))
    engine = create_engine(isolated, poolclass=NullPool, future=True)
    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        command.upgrade(config, "head")
        with engine.connect() as conn:
            live = [
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = :s AND table_type = 'BASE TABLE'"
                    ),
                    {"s": schema},
                )
            ]
            edges = [
                (r[0], r[1])
                for r in conn.execute(
                    text(
                        "SELECT DISTINCT c.relname, p.relname FROM pg_constraint k "
                        "JOIN pg_class c ON c.oid = k.conrelid "
                        "JOIN pg_class p ON p.oid = k.confrelid "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE k.contype = 'f' AND n.nspname = :s"
                    ),
                    {"s": schema},
                )
            ]
        assert purge.classification_errors(live, edges) == []
        assert set(live) == _metadata_tables() | {"alembic_version"}
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
