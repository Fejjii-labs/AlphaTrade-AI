"""Copy the whole staging database to another PostgreSQL server (operator tool).

Built for the Render (PostgreSQL 18) to Supabase (PostgreSQL 17) move, so it needs
no ``pg_dump``: the target schema comes from Alembic at the source's revision and
the rows are streamed table by table with ``COPY`` in plain text form, which reads
the same on both major versions.

Steps (``run_move``):

1. Refuse unless the environment is staging/local and real trading is off, the two
   URLs point at different servers, and (without ``--resume``) the target's
   ``public`` schema has no tables.
2. ``alembic upgrade <source revision>`` on the target.
3. Copy every table, parents before children. Tables that reference each other
   (including self references) are copied in one transaction with those foreign
   keys made ``DEFERRABLE`` for the load and restored afterwards; the
   append-only/immutability triggers are disabled per table inside that same
   transaction, so a crash leaves them enabled. Only the table owner rights the
   Alembic run already gives are needed, not superuser.
4. Set every sequence to at least the source value and the column maximum.
5. Verify row counts for every table and a checksum of the first/last rows by
   primary key, and that ``alembic_version`` matches.

URLs are read from the environment and never printed: logs show the host suffix
(for example ``*.supabase.com``) only.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from app.core.config import Environment, Settings

SOURCE_ENV = "SOURCE_DATABASE_URL"
TARGET_ENV = "TARGET_DATABASE_URL"
MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"
OPEN_POSITION_TABLES = ("positions", "journal_trades")
# One mover per target database at a time (session advisory lock).
_MOVE_LOCK_KEY = 0x41544D4F5645
_SESSION_SETTINGS = (
    # Identical text output on both servers (COPY and checksums), no time limits.
    "SET statement_timeout = 0",
    "SET lock_timeout = '30s'",
    "SET idle_in_transaction_session_timeout = 0",
    "SET TimeZone = 'UTC'",
    "SET DateStyle = 'ISO, YMD'",
    "SET IntervalStyle = 'postgres'",
    "SET extra_float_digits = 1",
    "SET bytea_output = 'hex'",
    "SET client_encoding = 'UTF8'",
)

Log = Callable[[str], None]
# table, columns -> COPY text chunks for that table.
Feed = Callable[[str, Sequence[str]], Iterator[bytes]]


class MoveRefusedError(RuntimeError):
    """A guard refused the run. Messages never contain a URL or a secret."""


@dataclass(frozen=True, slots=True)
class ForeignKey:
    name: str
    table: str
    parent: str
    deferrable: bool


@dataclass(frozen=True, slots=True)
class Catalog:
    """What the loader needs to know about the target schema (``public`` only)."""

    tables: tuple[str, ...]
    columns: Mapping[str, tuple[str, ...]]
    primary_keys: Mapping[str, tuple[str, ...]]
    foreign_keys: tuple[ForeignKey, ...]
    triggers: Mapping[str, tuple[str, ...]]

    def groups(self) -> list[tuple[str, ...]]:
        return copy_groups(self.tables, self.foreign_keys)


@dataclass(slots=True)
class TableCheck:
    table: str
    source_rows: int
    target_rows: int
    checksum_match: bool | None

    @property
    def ok(self) -> bool:
        return self.source_rows == self.target_rows and self.checksum_match is not False


@dataclass(slots=True)
class MoveReport:
    revision: tuple[str, ...] = ()
    copied: dict[str, str] = field(default_factory=dict)
    checks: list[TableCheck] = field(default_factory=list)
    sequences: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and all(check.ok for check in self.checks)


# --- URLs -----------------------------------------------------------------------------


def _parse(raw: str | None, label: str) -> Any:
    from sqlalchemy.engine import make_url

    if not raw or not raw.strip():
        raise MoveRefusedError(f"{label} is not set")
    try:
        url = make_url(raw.strip())
    except Exception:  # parser errors can echo the URL
        raise MoveRefusedError(f"{label} is not a valid database URL") from None
    if url.get_backend_name() not in {"postgres", "postgresql"}:
        raise MoveRefusedError(f"{label} is not a PostgreSQL URL")
    return url


def libpq_url(raw: str | None, label: str = "database URL") -> str:
    """``postgresql://`` form for psycopg (accepts postgres:// and +psycopg URLs)."""
    url = _parse(raw, label)
    return str(url.set(drivername="postgresql").render_as_string(hide_password=False))


def sqlalchemy_url(raw: str | None, label: str = "database URL") -> str:
    url = _parse(raw, label)
    return str(url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False))


def host_label(raw: str | None) -> str:
    """Host suffix safe to print: ``*.supabase.com``, ``127.0.0.1``, ``unknown``."""
    try:
        host = (_parse(raw, "url").host or "").lower()
    except MoveRefusedError:
        return "unknown"
    if not host:
        return "local-socket"
    if host.replace(".", "").isdigit() or host == "localhost" or ":" in host:
        return host
    labels = host.split(".")
    return host if len(labels) <= 2 else "*." + ".".join(labels[-2:])


def read_url(env_name: str) -> str:
    return libpq_url(os.environ.get(env_name), env_name)


# --- Guards ---------------------------------------------------------------------------


def settings_refusals(settings: Settings) -> list[str]:
    reasons: list[str] = []
    if settings.enable_real_trading or settings.real_trading_enabled:
        reasons.append("real trading is enabled")
    if settings.environment not in {Environment.STAGING, Environment.LOCAL}:
        reasons.append(f"environment is {settings.environment}, not staging or local")
    return reasons


def open_position_counts(conn: psycopg.Connection[Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    present = set(list_tables(conn))
    for table in OPEN_POSITION_TABLES:
        if table not in present:
            continue
        query = sql.SQL("SELECT count(*) FROM {} WHERE upper(status::text) = 'OPEN'").format(
            sql.Identifier(table)
        )
        row = conn.execute(query).fetchone()
        counts[table] = int(row[0]) if row else 0
    return counts


def server_identity(conn: psycopg.Connection[Any]) -> tuple[str, ...]:
    row = conn.execute(
        "SELECT current_database(), pg_postmaster_start_time()::text, "
        "coalesce(inet_server_port(), 0)::text, "
        "(SELECT oid::text FROM pg_database WHERE datname = current_database())"
    ).fetchone()
    return tuple(str(value) for value in row) if row else ()


# --- Catalog --------------------------------------------------------------------------


def connect(url: str, *, autocommit: bool = True) -> psycopg.Connection[Any]:
    """Session with fixed output settings. ``autocommit=False`` is the read side:
    one REPEATABLE READ, read-only snapshot until the caller ends it."""
    conn = psycopg.connect(url, autocommit=autocommit, connect_timeout=15)
    for statement in _SESSION_SETTINGS:
        conn.execute(statement)
    if not autocommit:
        conn.commit()
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
    return conn


def list_tables(conn: psycopg.Connection[Any]) -> list[str]:
    """Base and partitioned tables in ``public`` (partitions load through the parent)."""
    rows = conn.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition "
        "ORDER BY c.relname"
    ).fetchall()
    return [str(row[0]) for row in rows]


def read_catalog(conn: psycopg.Connection[Any]) -> Catalog:
    tables = tuple(name for name in list_tables(conn) if name != "alembic_version")
    wanted = set(tables)
    columns: dict[str, list[str]] = {name: [] for name in tables}
    for table, column in conn.execute(
        "SELECT c.relname, a.attname FROM pg_attribute a "
        "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped "
        "AND a.attgenerated = '' ORDER BY c.relname, a.attnum"
    ).fetchall():
        if table in wanted:
            columns[str(table)].append(str(column))
    primary: dict[str, tuple[str, ...]] = {}
    for table, keys in conn.execute(
        "SELECT c.relname, array_agg(a.attname ORDER BY k.ord) FROM pg_index i "
        "JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum "
        "WHERE n.nspname = 'public' AND i.indisprimary GROUP BY c.relname"
    ).fetchall():
        primary[str(table)] = tuple(str(key) for key in keys)
    foreign = tuple(
        ForeignKey(str(name), str(child), str(parent), bool(deferrable))
        for name, child, parent, deferrable in conn.execute(
            "SELECT con.conname, ch.relname, pa.relname, con.condeferrable "
            "FROM pg_constraint con JOIN pg_class ch ON ch.oid = con.conrelid "
            "JOIN pg_class pa ON pa.oid = con.confrelid "
            "JOIN pg_namespace n ON n.oid = con.connamespace "
            "WHERE con.contype = 'f' AND n.nspname = 'public' ORDER BY ch.relname, con.conname"
        ).fetchall()
        if child in wanted and parent in wanted
    )
    triggers: dict[str, list[str]] = {}
    for table, name in conn.execute(
        "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND NOT t.tgisinternal AND t.tgenabled = 'O' "
        "ORDER BY c.relname, t.tgname"
    ).fetchall():
        if table in wanted:
            triggers.setdefault(str(table), []).append(str(name))
    return Catalog(
        tables=tables,
        columns={name: tuple(cols) for name, cols in columns.items()},
        primary_keys=primary,
        foreign_keys=foreign,
        triggers={name: tuple(names) for name, names in triggers.items()},
    )


def copy_groups(tables: Iterable[str], foreign_keys: Iterable[ForeignKey]) -> list[tuple[str, ...]]:
    """Strongly connected components in dependency order (parents first).

    A table that references itself, or tables that reference each other, form
    one group loaded in one transaction. Deterministic for a given schema.
    """
    names = sorted(set(tables))
    parents: dict[str, set[str]] = {name: set() for name in names}
    for fk in foreign_keys:
        if fk.table in parents and fk.parent in parents and fk.table != fk.parent:
            parents[fk.table].add(fk.parent)

    # Tarjan's algorithm, iterative. Components come out parents first, because
    # edges point child -> parent and Tarjan emits sinks first.
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    groups: list[tuple[str, ...]] = []
    counter = 0
    for root in names:
        if root in index:
            continue
        work: list[tuple[str, Iterator[str]]] = [(root, iter(sorted(parents[root])))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, edges = work[-1]
            advanced = False
            for nxt in edges:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(sorted(parents[nxt]))))
                    advanced = True
                    break
                if nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                groups.append(tuple(sorted(component)))
    return groups


# --- Schema ---------------------------------------------------------------------------


def read_revisions(conn: psycopg.Connection[Any]) -> tuple[str, ...]:
    if "alembic_version" not in list_tables(conn):
        return ()
    rows = conn.execute("SELECT version_num FROM alembic_version ORDER BY 1").fetchall()
    return tuple(str(row[0]) for row in rows)


def known_revision(revision: str) -> bool:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    try:
        return ScriptDirectory.from_config(config).get_revision(revision) is not None
    except Exception:
        return False


def upgrade_schema(target_url: str, revisions: Sequence[str]) -> None:
    """Create the schema on the target with Alembic, at the source's revision(s)."""
    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    previous = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = sqlalchemy_url(target_url)
    try:
        for revision in revisions:
            command.upgrade(config, revision)
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = previous


# --- Data -----------------------------------------------------------------------------


def _ident_list(names: Sequence[str]) -> sql.Composable:
    return sql.SQL(", ").join(sql.Identifier(name) for name in names)


def count_rows(conn: psycopg.Connection[Any], table: str) -> int:
    row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()
    return int(row[0]) if row else 0


def copy_out(conn: psycopg.Connection[Any], table: str, columns: Sequence[str]) -> Iterator[bytes]:
    """Stream one table as COPY text chunks (memory-bounded)."""
    query = sql.SQL("COPY (SELECT {} FROM {}) TO STDOUT").format(
        _ident_list(columns), sql.Identifier(table)
    )
    with conn.cursor().copy(query) as copy:
        for chunk in copy:
            yield bytes(chunk)


def connection_feed(conn: psycopg.Connection[Any]) -> Feed:
    return lambda table, columns: copy_out(conn, table, columns)


def load_group(
    target: psycopg.Connection[Any],
    group: Sequence[str],
    catalog: Catalog,
    feed: Feed,
    expected: Mapping[str, int],
    *,
    resume: bool,
) -> dict[str, str]:
    """Load one dependency group in one target transaction.

    With ``resume`` a table whose row count already equals ``expected`` is
    skipped; otherwise any rows on the target (an interrupted copy, or rows a
    migration seeded) are deleted first. Returns ``table -> copied|skipped``.
    """
    members = set(group)
    internal = [
        fk
        for fk in catalog.foreign_keys
        if fk.table in members and fk.parent in members and not fk.deferrable
    ]
    outcome: dict[str, str] = {}
    with target.transaction():
        for fk in internal:
            target.execute(
                sql.SQL("ALTER TABLE {} ALTER CONSTRAINT {} DEFERRABLE INITIALLY DEFERRED").format(
                    sql.Identifier(fk.table), sql.Identifier(fk.name)
                )
            )
        target.execute("SET CONSTRAINTS ALL DEFERRED")
        for table in group:
            for trigger in catalog.triggers.get(table, ()):
                target.execute(
                    sql.SQL("ALTER TABLE {} DISABLE TRIGGER {}").format(
                        sql.Identifier(table), sql.Identifier(trigger)
                    )
                )
        for table in group:
            present = count_rows(target, table)
            if resume and present == expected.get(table, -1):
                outcome[table] = "skipped"
                continue
            if present:
                target.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(table)))
            columns = catalog.columns[table]
            query = sql.SQL("COPY {} ({}) FROM STDIN").format(
                sql.Identifier(table), _ident_list(columns)
            )
            with target.cursor().copy(query) as copy:
                for chunk in feed(table, columns):
                    copy.write(chunk)
            outcome[table] = "copied"
        # Check every deferred foreign key now, while the transaction can still fail.
        target.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for fk in internal:
            target.execute(
                sql.SQL("ALTER TABLE {} ALTER CONSTRAINT {} NOT DEFERRABLE").format(
                    sql.Identifier(fk.table), sql.Identifier(fk.name)
                )
            )
        for table in group:
            for trigger in catalog.triggers.get(table, ()):
                target.execute(
                    sql.SQL("ALTER TABLE {} ENABLE TRIGGER {}").format(
                        sql.Identifier(table), sql.Identifier(trigger)
                    )
                )
    return outcome


def sequence_values(conn: psycopg.Connection[Any]) -> dict[str, int]:
    """Current value of every sequence in ``public`` that has been used."""
    rows = conn.execute(
        "SELECT sequencename, last_value FROM pg_sequences "
        "WHERE schemaname = 'public' AND last_value IS NOT NULL"
    ).fetchall()
    return {str(name): int(value) for name, value in rows}


def reset_sequences(
    target: psycopg.Connection[Any], source_values: Mapping[str, int]
) -> dict[str, int]:
    """Set each target sequence to max(source value, max of its owning column)."""
    owners = target.execute(
        "SELECT s.relname, t.relname, a.attname FROM pg_class s "
        "JOIN pg_namespace n ON n.oid = s.relnamespace "
        "LEFT JOIN pg_depend d ON d.objid = s.oid AND d.classid = 'pg_class'::regclass "
        "AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i') "
        "LEFT JOIN pg_class t ON t.oid = d.refobjid "
        "LEFT JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid "
        "WHERE s.relkind = 'S' AND n.nspname = 'public' ORDER BY s.relname"
    ).fetchall()
    applied: dict[str, int] = {}
    for sequence, table, column in owners:
        candidates = [source_values.get(str(sequence))]
        if table and column:
            row = target.execute(
                sql.SQL("SELECT max({})::bigint FROM {}").format(
                    sql.Identifier(str(column)), sql.Identifier(str(table))
                )
            ).fetchone()
            candidates.append(int(row[0]) if row and row[0] is not None else None)
        values = [value for value in candidates if value is not None]
        if not values:
            continue
        qualified = sql.Identifier("public", str(sequence)).as_string(target)
        target.execute("SELECT setval(%s::regclass, %s, true)", (qualified, max(values)))
        applied[str(sequence)] = max(values)
    return applied


def sample_checksum(
    conn: psycopg.Connection[Any],
    table: str,
    columns: Sequence[str],
    key: Sequence[str],
    sample: int,
) -> str | None:
    """SHA-256 over the first and last ``sample`` rows by primary key.

    Keys are ordered as text in the "C" collation so both servers pick the same
    rows whatever their locale. Tables without a primary key return None.
    """
    if not key or sample <= 0:
        return None
    digest = hashlib.sha256()
    for direction in (sql.SQL("ASC"), sql.SQL("DESC")):
        order_by = sql.SQL(", ").join(
            sql.SQL('({}::text) COLLATE "C" {}').format(sql.Identifier(name), direction)
            for name in key
        )
        query = sql.SQL("SELECT md5(ROW({})::text) FROM {} ORDER BY {} LIMIT %s").format(
            _ident_list(columns), sql.Identifier(table), order_by
        )
        for (row_hash,) in conn.execute(query, (sample,)).fetchall():
            digest.update(str(row_hash).encode())
        digest.update(b"|")
    return digest.hexdigest()


def verify(
    source: psycopg.Connection[Any] | None,
    target: psycopg.Connection[Any],
    catalog: Catalog,
    expected: Mapping[str, int],
    *,
    sample: int,
    source_checksums: Mapping[str, str | None] | None = None,
) -> list[TableCheck]:
    """Row counts for every table; checksum sample against the source connection
    (move) or stored checksums (restore)."""
    checks: list[TableCheck] = []
    for table in catalog.tables:
        columns = catalog.columns[table]
        key = catalog.primary_keys.get(table, ())
        target_sum = sample_checksum(target, table, columns, key, sample)
        if source is not None:
            source_sum = sample_checksum(source, table, columns, key, sample)
        else:
            source_sum = (source_checksums or {}).get(table)
        match = None if target_sum is None or source_sum is None else target_sum == source_sum
        checks.append(TableCheck(table, expected.get(table, -1), count_rows(target, table), match))
    return checks


def probe_target(target_url: str, log: Log) -> None:
    """Check what a pooler in front of the target supports, writing nothing.

    COPY into a temporary table (rolled back), and whether libpq ``options`` (the
    app's per-connection statement and lock timeouts) reach the server.
    """
    try:
        with psycopg.connect(target_url, connect_timeout=15) as conn:
            conn.execute("CREATE TEMP TABLE db_move_probe (n integer)")
            with conn.cursor().copy("COPY db_move_probe (n) FROM STDIN") as copy:
                copy.write(b"1\n2\n")
            row = conn.execute("SELECT count(*) FROM db_move_probe").fetchone()
            conn.rollback()
            log(f"target_copy_probe={'ok' if row and row[0] == 2 else 'wrong_count'}")
    except psycopg.Error as exc:
        log(f"target_copy_probe=failed {describe_error(exc)}")
    try:
        with psycopg.connect(
            target_url, connect_timeout=15, options="-c statement_timeout=123457"
        ) as conn:
            row = conn.execute("SHOW statement_timeout").fetchone()
            honoured = row is not None and str(row[0]) in {"123457ms", "123457"}
            log(f"target_startup_options={'honoured' if honoured else 'ignored'}")
    except psycopg.Error as exc:
        log(f"target_startup_options=refused {describe_error(exc)}")


def describe_error(exc: psycopg.Error) -> str:
    """Error class, SQLSTATE and object names only: driver messages can carry
    connection details or row values."""
    diag = exc.diag
    parts = [type(exc).__name__, f"sqlstate={exc.sqlstate or '-'}"]
    for name in ("table_name", "column_name", "constraint_name"):
        value = getattr(diag, name, None)
        if value:
            parts.append(f"{name}={value}")
    return " ".join(parts)


# --- Orchestration --------------------------------------------------------------------


@contextmanager
def target_lock(target: psycopg.Connection[Any]) -> Iterator[None]:
    row = target.execute("SELECT pg_try_advisory_lock(%s)", (_MOVE_LOCK_KEY,)).fetchone()
    if not row or not row[0]:
        raise MoveRefusedError("another move or restore holds the target lock")
    try:
        yield
    finally:
        # A broken connection releases the lock itself; keep the original error.
        with suppress(psycopg.Error):
            target.execute("SELECT pg_advisory_unlock(%s)", (_MOVE_LOCK_KEY,))


def prepare_target(
    target: psycopg.Connection[Any], target_url: str, revisions: Sequence[str], *, resume: bool
) -> None:
    """Refuse a non-empty target (unless resuming at the same revision); create the schema."""
    if not revisions:
        raise MoveRefusedError("source has no alembic_version; refusing")
    unknown = [revision for revision in revisions if not known_revision(revision)]
    if unknown:
        raise MoveRefusedError(
            f"source revision {unknown} is not in this code's migrations; deploy matching code"
        )
    existing = list_tables(target)
    if existing and not resume:
        raise MoveRefusedError(
            f"target is not empty ({len(existing)} tables in public); use an empty database "
            "or --resume after an interrupted run"
        )
    if existing:
        found = read_revisions(target)
        if found != tuple(revisions):
            raise MoveRefusedError(
                f"--resume: target revision {list(found)} != source {list(revisions)}"
            )
        return
    upgrade_schema(target_url, revisions)
    if read_revisions(target) != tuple(revisions):
        raise MoveRefusedError("target alembic_version does not match after upgrade")


def schema_problems(source: Catalog, target: Catalog) -> list[str]:
    problems: list[str] = []
    if set(source.tables) != set(target.tables):
        problems.append(
            "table sets differ: only on source "
            f"{sorted(set(source.tables) - set(target.tables))}, only on target "
            f"{sorted(set(target.tables) - set(source.tables))}"
        )
    for table in sorted(set(source.tables) & set(target.tables)):
        if set(source.columns[table]) != set(target.columns[table]):
            problems.append(f"columns differ on {table}")
    return problems


def describe_source(source: psycopg.Connection[Any], catalog: Catalog, log: Log) -> dict[str, int]:
    """Per-table rows and sizes, in copy order. Returns the row counts."""
    size_row = source.execute("SELECT pg_database_size(current_database())").fetchone()
    log(f"source_database_bytes={int(size_row[0]) if size_row else 0}")
    sizes = dict(
        source.execute(
            "SELECT c.relname, pg_total_relation_size(c.oid) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
        ).fetchall()
    )
    counts: dict[str, int] = {}
    for position, group in enumerate(catalog.groups(), start=1):
        for table in group:
            counts[table] = count_rows(source, table)
            log(
                f"order={position} table={table} rows={counts[table]} "
                f"total_bytes={int(sizes.get(table, 0))}"
                + (" group=" + "+".join(group) if len(group) > 1 else "")
            )
    return counts


def run_move(
    source_url: str,
    target_url: str,
    settings: Settings,
    *,
    dry_run: bool,
    resume: bool = False,
    allow_open_positions: bool = False,
    checksum_sample: int = 500,
    log: Log = print,
) -> MoveReport:
    refusals = settings_refusals(settings)
    if refusals:
        raise MoveRefusedError("; ".join(refusals))
    log(f"source_host={host_label(source_url)} target_host={host_label(target_url)}")
    report = MoveReport()
    with connect(source_url, autocommit=False) as source, connect(target_url) as target:
        if server_identity(source) == server_identity(target):
            raise MoveRefusedError("source and target are the same database")
        for name, conn in (("source", source), ("target", target)):
            row = conn.execute("SHOW server_version").fetchone()
            log(f"{name}_server_version={row[0] if row else 'unknown'}")
        report.revision = read_revisions(source)
        log(f"source_revision={','.join(report.revision) or 'none'}")
        open_rows = open_position_counts(source)
        log("open_rows " + " ".join(f"{t}={n}" for t, n in open_rows.items()))
        source_catalog = read_catalog(source)
        counts = describe_source(source, source_catalog, log)
        log(f"target_tables_in_public={len(list_tables(target))}")
        if dry_run:
            source.rollback()
            probe_target(target_url, log)
            log("dry_run=true; nothing written")
            return report
        if any(open_rows.values()) and not allow_open_positions:
            raise MoveRefusedError(
                "open positions or journal trades on the source; close them, pause the "
                "worker, or pass --allow-open-positions"
            )
        with target_lock(target):
            prepare_target(target, target_url, report.revision, resume=resume)
            live = read_catalog(target)
            report.problems.extend(schema_problems(source_catalog, live))
            if report.problems:
                return report
            # Same column sets (checked above); COPY both ends in the source's order.
            catalog = replace(live, columns=source_catalog.columns)
            feed = connection_feed(source)
            for group in catalog.groups():
                outcome = load_group(target, group, catalog, feed, counts, resume=resume)
                report.copied.update(outcome)
                for table, state in outcome.items():
                    log(f"load table={table} state={state} rows={counts.get(table, 0)}")
            report.sequences = reset_sequences(target, sequence_values(source))
            log(f"sequences_reset={len(report.sequences)}")
            report.checks = verify(source, target, catalog, counts, sample=checksum_sample)
            if read_revisions(target) != report.revision:
                report.problems.append("alembic_version differs between source and target")
        source.rollback()
    for check in report.checks:
        if not check.ok:
            log(
                f"verify_failed table={check.table} source_rows={check.source_rows} "
                f"target_rows={check.target_rows} checksum_match={check.checksum_match}"
            )
    log(
        f"verified_tables={len(report.checks)} "
        f"checksummed={sum(1 for c in report.checks if c.checksum_match)} ok={report.ok}"
    )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--dry-run", action="store_true", help="report sizes and order only")
    parser.add_argument("--resume", action="store_true", help="continue an interrupted move")
    parser.add_argument("--allow-open-positions", action="store_true")
    parser.add_argument("--checksum-sample", type=int, default=500)
    parser.add_argument(
        "--source-env", default=SOURCE_ENV, help="name of the env var holding the source URL"
    )
    parser.add_argument(
        "--target-env", default=TARGET_ENV, help="name of the env var holding the target URL"
    )
    args = parser.parse_args(argv)

    from app.core.config import get_settings

    try:
        report = run_move(
            read_url(args.source_env),
            read_url(args.target_env),
            get_settings(),
            dry_run=args.dry_run,
            resume=args.resume,
            allow_open_positions=args.allow_open_positions,
            checksum_sample=args.checksum_sample,
        )
    except MoveRefusedError as exc:
        print(f"refused: {exc}")
        return 2
    except psycopg.Error as exc:
        print(f"failed: {describe_error(exc)}")
        return 1
    for problem in report.problems:
        print(f"problem: {problem}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
