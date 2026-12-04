"""Copy the whole staging database to another PostgreSQL server (operator tool).

Built for the Render (PostgreSQL 18) to Supabase (PostgreSQL 17) move, so it needs
no ``pg_dump``: the target schema comes from Alembic at the source's revision and
the rows are streamed table by table with ``COPY`` in plain text form, which reads
the same on both major versions.

Steps (``run_move``, shared with the backup restore through ``load``):

1. Refuse unless the environment is staging/local and real trading is off, the two
   URLs point at different servers, and the target's ``public`` schema has no
   tables. ``--resume`` is accepted only on a target this tool marked
   ``in_progress`` (``alphatrade_move.state``) at the same revision.
2. Mark the target ``in_progress``, then ``alembic upgrade <source revision>``, then
   revoke every privilege the Supabase Data API roles (``anon``, ``authenticated``)
   have on ``public``.
3. Copy every table, parents before children, each as one ordered COPY stream that
   is hashed (SHA-256) on the way through. Tables that reference each other
   (including self references) are loaded in one transaction with those foreign
   keys deferred; the append-only triggers are disabled only inside that
   transaction. Only table-owner rights are needed, not superuser.
   On ``--resume`` a table is recopied when its full hash differs from the source;
   it and every table that references it are truncated first. A target table with
   more rows than the source stops the run; nothing is deleted.
4. Set every sequence to at least the source value and the column maximum.
5. Verify every table's row count and full-content hash, ``alembic_version`` and
   the Data API privileges, then mark the target ``complete``.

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
# Roles Supabase's Data API (PostgREST) uses for client keys. None may touch public.
PUBLIC_API_ROLES = ("anon", "authenticated")
# The tool's own bookkeeping lives outside public, so table checks never see it.
MARKER_SCHEMA = "alphatrade_move"
IN_PROGRESS, COMPLETE = "in_progress", "complete"
# One mover per target database at a time (session advisory lock).
_MOVE_LOCK_KEY = 0x41544D4F5645
_SESSION_SETTINGS = (
    # Identical text output on both servers (COPY and hashes), no time limits.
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
    """What the loader needs to know about a schema (``public`` only)."""

    tables: tuple[str, ...]
    columns: Mapping[str, tuple[str, ...]]
    types: Mapping[str, Mapping[str, str]]
    primary_keys: Mapping[str, tuple[str, ...]]
    foreign_keys: tuple[ForeignKey, ...] = ()
    triggers: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def groups(self) -> list[tuple[str, ...]]:
        return copy_groups(self.tables, self.foreign_keys)

    def with_dependents(self, tables: Iterable[str]) -> set[str]:
        """``tables`` plus every table that references one of them, transitively."""
        children: dict[str, set[str]] = {}
        for fk in self.foreign_keys:
            children.setdefault(fk.parent, set()).add(fk.table)
        result = set(tables)
        pending = list(result)
        while pending:
            for child in children.get(pending.pop(), ()):
                if child not in result:
                    result.add(child)
                    pending.append(child)
        return result


@dataclass(slots=True)
class TableCheck:
    table: str
    source_rows: int
    target_rows: int
    hash_match: bool

    @property
    def ok(self) -> bool:
        return self.source_rows == self.target_rows and self.hash_match


@dataclass(slots=True)
class MoveReport:
    revision: tuple[str, ...] = ()
    copied: dict[str, str] = field(default_factory=dict)
    checks: list[TableCheck] = field(default_factory=list)
    sequences: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and bool(self.checks) and all(c.ok for c in self.checks)


@dataclass(slots=True)
class DataSource:
    """Rows to load: a live source snapshot (move) or a backup archive (restore).

    ``stream(table)`` yields the table's rows as COPY text ordered by primary key;
    ``hashes`` holds the SHA-256 of each full stream once known.
    """

    revision: tuple[str, ...]
    catalog: Catalog
    counts: Mapping[str, int]
    sequences: Mapping[str, int]
    stream: Callable[[str], Iterator[bytes]]
    hashes: dict[str, str] = field(default_factory=dict)

    def full_hash(self, table: str) -> str:
        if table not in self.hashes:
            for _ in self.stream(table):
                pass
        return self.hashes[table]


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


_GUEST_ROW = (
    "EXISTS (SELECT 1 FROM organizations o WHERE o.id = t.organization_id AND o.is_guest_sandbox)"
)


def open_position_counts(conn: psycopg.Connection[Any], *, guest: bool = False) -> dict[str, int]:
    """Open rows per table. Guest demo sandboxes hold sample rows that never change on an
    exchange, so they are counted apart (``guest=True``) and do not block a move."""
    counts: dict[str, int] = {}
    present = set(list_tables(conn))
    flagged = conn.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = 'organizations' AND column_name = 'is_guest_sandbox'"
    ).fetchone()
    for table in OPEN_POSITION_TABLES:
        if table not in present:
            continue
        if not flagged:  # a source older than the guest sandbox migration has no sandboxes
            scope = sql.SQL("AND false") if guest else sql.SQL("")
        else:
            scope = sql.SQL("AND " + ("" if guest else "NOT ") + _GUEST_ROW)
        query = sql.SQL("SELECT count(*) FROM {} t WHERE upper(t.status::text) = 'OPEN' {}").format(
            sql.Identifier(table), scope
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


def describe_error(exc: BaseException) -> str:
    """Error class, SQLSTATE and object names only: driver, SQLAlchemy, Alembic and
    HTTP messages can carry hosts, user names, endpoints or row values."""
    parts = [type(exc).__name__]
    if isinstance(exc, psycopg.Error):
        parts.append(f"sqlstate={exc.sqlstate or '-'}")
        for name in ("table_name", "column_name", "constraint_name"):
            value = getattr(exc.diag, name, None)
            if value:
                parts.append(f"{name}={value}")
    return " ".join(parts)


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
    types: dict[str, dict[str, str]] = {name: {} for name in tables}
    for table, column, type_name in conn.execute(
        "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
        "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped "
        "AND a.attgenerated = '' ORDER BY c.relname, a.attnum"
    ).fetchall():
        if table in wanted:
            columns[str(table)].append(str(column))
            types[str(table)][str(column)] = str(type_name)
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
        types=types,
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


def schema_problems(source: Catalog, target: Catalog) -> list[str]:
    """Differences in tables, column names or column types."""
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
            continue
        for column in source.columns[table]:
            source_type = source.types.get(table, {}).get(column)
            target_type = target.types.get(table, {}).get(column)
            if source_type != target_type:
                problems.append(f"type differs on {table}.{column}")
    return problems


# --- Schema and marker ----------------------------------------------------------------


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


def read_marker(conn: psycopg.Connection[Any]) -> tuple[str, str, str] | None:
    """``(kind, state, revision)`` this tool left on the target, or None."""
    row = conn.execute("SELECT to_regclass(%s)::text", (f"{MARKER_SCHEMA}.state",)).fetchone()
    if not row or row[0] is None:
        return None
    query = sql.SQL("SELECT kind, state, revision FROM {}.state WHERE id = 1").format(
        sql.Identifier(MARKER_SCHEMA)
    )
    found = conn.execute(query).fetchone()
    return (str(found[0]), str(found[1]), str(found[2])) if found else None


def write_marker(conn: psycopg.Connection[Any], kind: str, state: str, revision: str) -> None:
    schema = sql.Identifier(MARKER_SCHEMA)
    with conn.transaction():
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(schema))
        conn.execute(
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {}.state (id integer PRIMARY KEY CHECK (id = 1), "
                "kind text NOT NULL, state text NOT NULL, revision text NOT NULL, "
                "updated_at timestamptz NOT NULL DEFAULT now())"
            ).format(schema)
        )
        conn.execute(
            sql.SQL(
                "INSERT INTO {}.state (id, kind, state, revision) VALUES (1, %s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET kind = EXCLUDED.kind, state = EXCLUDED.state, "
                "revision = EXCLUDED.revision, updated_at = now()"
            ).format(schema),
            (kind, state, revision),
        )


def existing_roles(conn: psycopg.Connection[Any], names: Sequence[str]) -> list[str]:
    rows = conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) ORDER BY rolname", (list(names),)
    ).fetchall()
    return [str(row[0]) for row in rows]


_DEFAULT_ACL_KINDS = {"r": "TABLES", "S": "SEQUENCES", "f": "FUNCTIONS", "T": "TYPES"}
# Default privileges that decide what a role gets on a new object in the schema: the
# schema's own rows and the global rows (defaclnamespace = 0), which apply to every schema.
_DEFAULT_ACL_FOR_ROLE = (
    "FROM pg_default_acl d JOIN pg_roles o ON o.oid = d.defaclrole "
    "LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace, aclexplode(d.defaclacl) a "
    "WHERE (d.defaclnamespace = 0 OR n.nspname = %(s)s) "
    "AND d.defaclobjtype = ANY(%(kinds)s) AND a.grantee = %(r)s::regrole "
)
# Rows this session may change: its own and those of roles it can act as.
_MANAGEABLE = "pg_has_role(current_user, d.defaclrole, 'SET')"


def _acl_params(schema: str, role: str) -> dict[str, Any]:
    return {"s": schema, "r": role, "kinds": list(_DEFAULT_ACL_KINDS)}


def revoke_public_api(
    conn: psycopg.Connection[Any],
    roles: Sequence[str] = PUBLIC_API_ROLES,
    *,
    schema: str = "public",
) -> list[str]:
    """Remove every privilege the Data API roles have on the schema, now and by default.

    Now: tables (a table-level REVOKE also removes column-level grants), sequences and
    functions. By default: the schema's default privileges and the global ones
    (``pg_default_acl.defaclnamespace = 0``), for this session's role and for every role
    it can act as. Roles that do not exist are skipped."""
    present = existing_roles(conn, roles)
    target = sql.Identifier(schema)
    with conn.transaction():
        for role in present:
            name = sql.Identifier(role)
            for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
                conn.execute(
                    sql.SQL("REVOKE ALL ON ALL {} IN SCHEMA {} FROM {}").format(
                        sql.SQL(kind), target, name
                    )
                )
            defaults = conn.execute(
                "SELECT DISTINCT o.rolname, d.defaclnamespace = 0, d.defaclobjtype::text "
                + _DEFAULT_ACL_FOR_ROLE
                + "AND "
                + _MANAGEABLE,
                _acl_params(schema, role),
            ).fetchall()
            for owner, is_global, objtype in defaults:
                scope = sql.SQL("") if is_global else sql.SQL("IN SCHEMA {} ").format(target)
                conn.execute(
                    sql.SQL(
                        "ALTER DEFAULT PRIVILEGES FOR ROLE {} {}REVOKE ALL ON {} FROM {}"
                    ).format(
                        sql.Identifier(str(owner)),
                        scope,
                        sql.SQL(_DEFAULT_ACL_KINDS[str(objtype)]),
                        name,
                    )
                )
    return present


def public_api_privileges(
    conn: psycopg.Connection[Any],
    roles: Sequence[str] = PUBLIC_API_ROLES,
    *,
    schema: str = "public",
) -> dict[str, int]:
    """Per existing role: grants on the schema's objects (tables, columns, functions) plus
    the default grants, in the schema or global, that this session's role or a role it can
    act as would hand it on new objects. 0 means the role can read nothing."""
    result: dict[str, int] = {}
    for role in existing_roles(conn, roles):
        row = conn.execute(
            "SELECT (SELECT count(*) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a "
            "WHERE n.nspname = %(s)s AND a.grantee = %(r)s::regrole) "
            "+ (SELECT count(*) FROM pg_attribute t JOIN pg_class c ON c.oid = t.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(t.attacl) a "
            "WHERE n.nspname = %(s)s AND NOT t.attisdropped AND a.grantee = %(r)s::regrole) "
            "+ (SELECT count(*) FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace, aclexplode(p.proacl) a "
            "WHERE n.nspname = %(s)s AND a.grantee = %(r)s::regrole) "
            "+ (SELECT count(*) " + _DEFAULT_ACL_FOR_ROLE + "AND " + _MANAGEABLE + ")",
            _acl_params(schema, role),
        ).fetchone()
        result[role] = int(row[0]) if row else 0
    return result


def unmanaged_default_grants(
    conn: psycopg.Connection[Any],
    roles: Sequence[str] = PUBLIC_API_ROLES,
    *,
    schema: str = "public",
) -> int:
    """Default grants to the Data API roles that belong to roles this session cannot act as.

    They apply only to objects those roles create, never to the tables this tool or the app
    creates, and this session cannot change them. They are reported, not failed."""
    total = 0
    for role in existing_roles(conn, roles):
        row = conn.execute(
            "SELECT count(*) " + _DEFAULT_ACL_FOR_ROLE + "AND NOT " + _MANAGEABLE,
            _acl_params(schema, role),
        ).fetchone()
        total += int(row[0]) if row else 0
    return total


# --- Data -----------------------------------------------------------------------------


def _ident_list(names: Sequence[str]) -> sql.Composable:
    return sql.SQL(", ").join(sql.Identifier(name) for name in names)


def _order_by(catalog: Catalog, table: str) -> sql.Composable:
    """A total order both servers agree on: key columns as text in the "C" collation
    (whole-row text for a table without a primary key)."""
    key = catalog.primary_keys.get(table, ())
    if not key:
        return sql.SQL('(ROW({})::text) COLLATE "C"').format(_ident_list(catalog.columns[table]))
    return sql.SQL(", ").join(
        sql.SQL('({}::text) COLLATE "C"').format(sql.Identifier(name)) for name in key
    )


def count_rows(conn: psycopg.Connection[Any], table: str) -> int:
    row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()
    return int(row[0]) if row else 0


def copy_out(conn: psycopg.Connection[Any], catalog: Catalog, table: str) -> Iterator[bytes]:
    """Stream one table as COPY text in key order (memory-bounded)."""
    query = sql.SQL("COPY (SELECT {} FROM {} ORDER BY {}) TO STDOUT").format(
        _ident_list(catalog.columns[table]), sql.Identifier(table), _order_by(catalog, table)
    )
    with conn.cursor().copy(query) as copy:
        for chunk in copy:
            yield bytes(chunk)


def hashed(chunks: Iterable[bytes], done: Callable[[str], None]) -> Iterator[bytes]:
    """Pass chunks through; call ``done`` with the SHA-256 once fully consumed."""
    digest = hashlib.sha256()
    for chunk in chunks:
        digest.update(chunk)
        yield chunk
    done(digest.hexdigest())


def table_hash(conn: psycopg.Connection[Any], catalog: Catalog, table: str) -> str:
    digest = hashlib.sha256()
    for chunk in copy_out(conn, catalog, table):
        digest.update(chunk)
    return digest.hexdigest()


def sequence_values(conn: psycopg.Connection[Any]) -> dict[str, int]:
    """Current value of every sequence in ``public`` that has been used."""
    rows = conn.execute(
        "SELECT sequencename, last_value FROM pg_sequences "
        "WHERE schemaname = 'public' AND last_value IS NOT NULL"
    ).fetchall()
    return {str(name): int(value) for name, value in rows}


def connection_source(conn: psycopg.Connection[Any]) -> DataSource:
    """Data source over a source snapshot (``connect(..., autocommit=False)``)."""
    catalog = read_catalog(conn)
    data = DataSource(
        revision=read_revisions(conn),
        catalog=catalog,
        counts={table: count_rows(conn, table) for table in catalog.tables},
        sequences=sequence_values(conn),
        stream=lambda table: iter(()),
    )

    def stream(table: str) -> Iterator[bytes]:
        return hashed(copy_out(conn, catalog, table), lambda h: data.hashes.__setitem__(table, h))

    data.stream = stream
    return data


def _toggle_triggers(
    target: psycopg.Connection[Any], catalog: Catalog, tables: Iterable[str], action: str
) -> None:
    for table in tables:
        for trigger in catalog.triggers.get(table, ()):
            target.execute(
                sql.SQL("ALTER TABLE {} {} TRIGGER {}").format(
                    sql.Identifier(table), sql.SQL(action), sql.Identifier(trigger)
                )
            )


def truncate_tables(target: psycopg.Connection[Any], catalog: Catalog, tables: set[str]) -> None:
    """Empty ``tables`` in one statement (callers include every referencing table)."""
    if not tables:
        return
    ordered = sorted(tables)
    with target.transaction():
        _toggle_triggers(target, catalog, ordered, "DISABLE")
        target.execute(sql.SQL("TRUNCATE TABLE {}").format(_ident_list(ordered)))
        _toggle_triggers(target, catalog, ordered, "ENABLE")


def load_group(
    target: psycopg.Connection[Any],
    group: Sequence[str],
    catalog: Catalog,
    stream: Callable[[str], Iterator[bytes]],
    *,
    tables: set[str],
) -> list[str]:
    """Load the members of one dependency group named in ``tables``, in one target
    transaction. Each must be empty: this function never deletes. Returns them."""
    load = [table for table in group if table in tables]
    if not load:
        return []
    members = set(group)
    internal = [
        fk
        for fk in catalog.foreign_keys
        if fk.table in members and fk.parent in members and not fk.deferrable
    ]
    with target.transaction():
        for fk in internal:
            target.execute(
                sql.SQL("ALTER TABLE {} ALTER CONSTRAINT {} DEFERRABLE INITIALLY DEFERRED").format(
                    sql.Identifier(fk.table), sql.Identifier(fk.name)
                )
            )
        target.execute("SET CONSTRAINTS ALL DEFERRED")
        _toggle_triggers(target, catalog, load, "DISABLE")
        for table in load:
            if count_rows(target, table):
                raise MoveRefusedError(f"{table} is not empty on the target; refusing to load")
            query = sql.SQL("COPY {} ({}) FROM STDIN").format(
                sql.Identifier(table), _ident_list(catalog.columns[table])
            )
            with target.cursor().copy(query) as copy:
                for chunk in stream(table):
                    copy.write(chunk)
        # Check every deferred foreign key now, while the transaction can still fail.
        target.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for fk in internal:
            target.execute(
                sql.SQL("ALTER TABLE {} ALTER CONSTRAINT {} NOT DEFERRABLE").format(
                    sql.Identifier(fk.table), sql.Identifier(fk.name)
                )
            )
        _toggle_triggers(target, catalog, load, "ENABLE")
    return load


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


def verify(target: psycopg.Connection[Any], catalog: Catalog, data: DataSource) -> list[TableCheck]:
    """Row count and full-content hash of every table against the data source."""
    return [
        TableCheck(
            table,
            data.counts.get(table, -1),
            count_rows(target, table),
            table_hash(target, catalog, table) == data.full_hash(table),
        )
        for table in catalog.tables
    ]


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


def probe_target(target_url: str, log: Log, roles: Sequence[str] = PUBLIC_API_ROLES) -> None:
    """Check the target without writing: COPY through the pooler (temporary table,
    rolled back), whether libpq ``options`` reach the server (the app's statement
    and lock timeouts), Data API role privileges on public, and the move marker."""
    try:
        with psycopg.connect(target_url, connect_timeout=15) as conn:
            conn.execute("CREATE TEMP TABLE db_move_probe (n integer)")
            with conn.cursor().copy("COPY db_move_probe (n) FROM STDIN") as copy:
                copy.write(b"1\n2\n")
            row = conn.execute("SELECT count(*) FROM db_move_probe").fetchone()
            conn.rollback()
            log(f"target_copy_probe={'ok' if row and row[0] == 2 else 'wrong_count'}")
            present = existing_roles(conn, roles)
            grants = public_api_privileges(conn, roles)
            log(
                f"target_data_api_roles={','.join(present) or 'none'} "
                + " ".join(f"{role}_public_privileges={n}" for role, n in grants.items())
                + f" default_grants_of_other_owners={unmanaged_default_grants(conn, roles)}"
            )
            marker = read_marker(conn)
            log(f"target_marker={'none' if marker is None else marker[0] + ':' + marker[1]}")
    except psycopg.Error as exc:
        log(f"target_probe=failed {describe_error(exc)}")
    try:
        with psycopg.connect(
            target_url, connect_timeout=15, options="-c statement_timeout=123457"
        ) as conn:
            row = conn.execute("SHOW statement_timeout").fetchone()
            honoured = row is not None and str(row[0]) in {"123457ms", "123457"}
            log(f"target_startup_options={'honoured' if honoured else 'ignored'}")
    except psycopg.Error as exc:
        log(f"target_startup_options=refused {describe_error(exc)}")


def describe_source(source: psycopg.Connection[Any], data: DataSource, log: Log) -> None:
    """Per-table rows and sizes, in copy order."""
    size_row = source.execute("SELECT pg_database_size(current_database())").fetchone()
    log(f"source_database_bytes={int(size_row[0]) if size_row else 0}")
    sizes = dict(
        source.execute(
            "SELECT c.relname, pg_total_relation_size(c.oid) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
        ).fetchall()
    )
    for position, group in enumerate(data.catalog.groups(), start=1):
        for table in group:
            log(
                f"order={position} table={table} rows={data.counts[table]} "
                f"total_bytes={int(sizes.get(table, 0))}"
                + (" group=" + "+".join(group) if len(group) > 1 else "")
            )


def _prepare(
    target: psycopg.Connection[Any], target_url: str, data: DataSource, kind: str, resume: bool
) -> None:
    revision = ",".join(data.revision)
    if not data.revision:
        raise MoveRefusedError("source has no alembic_version; refusing")
    unknown = [rev for rev in data.revision if not known_revision(rev)]
    if unknown:
        raise MoveRefusedError(
            f"source revision {unknown} is not in this code's migrations; deploy matching code"
        )
    marker = read_marker(target)
    if resume:
        if marker is None or marker[1] != IN_PROGRESS:
            raise MoveRefusedError(
                "--resume needs a target this tool left in progress "
                f"(found {'no marker' if marker is None else marker[1]}); refusing"
            )
        if marker[2] != revision or read_revisions(target) != data.revision:
            raise MoveRefusedError("--resume: target revision differs from the source")
        return
    existing = list_tables(target)
    if existing:
        raise MoveRefusedError(
            f"target is not empty ({len(existing)} tables in public); use an empty database "
            "or --resume after an interrupted run"
        )
    write_marker(target, kind, IN_PROGRESS, revision)
    upgrade_schema(target_url, data.revision)
    if read_revisions(target) != data.revision:
        raise MoveRefusedError("target alembic_version does not match after upgrade")


def load(
    target: psycopg.Connection[Any],
    target_url: str,
    data: DataSource,
    *,
    kind: str,
    resume: bool,
    log: Log = print,
    roles: Sequence[str] = PUBLIC_API_ROLES,
) -> MoveReport:
    """Load ``data`` into the target (move and restore). Caller holds ``target_lock``."""
    report = MoveReport(revision=data.revision)
    _prepare(target, target_url, data, kind, resume)
    revoked = revoke_public_api(target, roles)
    log(f"data_api_privileges_revoked={','.join(revoked) or 'none (roles absent)'}")
    live = read_catalog(target)
    report.problems.extend(schema_problems(data.catalog, live))
    if report.problems:
        return report
    # Same columns and types (checked above); COPY both ends in the source's order.
    catalog = replace(live, columns=data.catalog.columns)
    present = {table: count_rows(target, table) for table in catalog.tables}
    if resume:
        over = [t for t in catalog.tables if present[t] > data.counts.get(t, 0)]
        if over:
            raise MoveRefusedError(
                f"target has more rows than the source in {over}; refusing to delete"
            )
        stale = {
            table
            for table in catalog.tables
            if present[table] != data.counts.get(table, 0)
            or (present[table] and table_hash(target, catalog, table) != data.full_hash(table))
        }
    else:
        stale = set(catalog.tables)
    # A stale table is emptied together with every table that references it (their
    # rows would block the TRUNCATE or point at rows about to be reloaded); all of
    # them are reloaded. Rows a migration seeded are replaced the same way.
    reload = catalog.with_dependents(stale)
    if any(present[table] for table in reload):
        truncate_tables(target, catalog, reload)
    for group in catalog.groups():
        for table in load_group(target, group, catalog, data.stream, tables=reload):
            report.copied[table] = "copied"
            log(f"load table={table} rows={data.counts.get(table, 0)}")
    for table in catalog.tables:
        report.copied.setdefault(table, "unchanged")
    report.sequences = reset_sequences(target, data.sequences)
    log(f"sequences_reset={len(report.sequences)}")
    report.checks = verify(target, catalog, data)
    if read_revisions(target) != data.revision:
        report.problems.append("alembic_version differs between source and target")
    grants = public_api_privileges(target, roles)
    log(" ".join(f"{role}_public_privileges={n}" for role, n in grants.items()) or "no_api_roles")
    if any(grants.values()):
        report.problems.append(f"Data API roles still have privileges on public: {grants}")
    log(f"default_grants_of_other_owners={unmanaged_default_grants(target, roles)}")
    for check in report.checks:
        if not check.ok:
            log(
                f"verify_failed table={check.table} source_rows={check.source_rows} "
                f"target_rows={check.target_rows} hash_match={check.hash_match}"
            )
    if report.ok:
        write_marker(target, kind, COMPLETE, ",".join(data.revision))
    log(
        f"verified_tables={len(report.checks)} "
        f"copied={sum(1 for s in report.copied.values() if s == 'copied')} ok={report.ok}"
    )
    return report


def run_move(
    source_url: str,
    target_url: str,
    settings: Settings,
    *,
    dry_run: bool,
    resume: bool = False,
    allow_open_positions: bool = False,
    log: Log = print,
    roles: Sequence[str] = PUBLIC_API_ROLES,
) -> MoveReport:
    refusals = settings_refusals(settings)
    if refusals:
        raise MoveRefusedError("; ".join(refusals))
    log(f"source_host={host_label(source_url)} target_host={host_label(target_url)}")
    with connect(source_url, autocommit=False) as source, connect(target_url) as target:
        if server_identity(source) == server_identity(target):
            raise MoveRefusedError("source and target are the same database")
        for name, conn in (("source", source), ("target", target)):
            row = conn.execute("SHOW server_version").fetchone()
            log(f"{name}_server_version={row[0] if row else 'unknown'}")
        data = connection_source(source)
        log(f"source_revision={','.join(data.revision) or 'none'}")
        open_rows = open_position_counts(source)
        log("open_rows " + " ".join(f"{t}={n}" for t, n in open_rows.items()))
        sample = open_position_counts(source, guest=True)
        log("open_rows_guest_sandbox " + " ".join(f"{t}={n}" for t, n in sample.items()))
        describe_source(source, data, log)
        log(f"target_tables_in_public={len(list_tables(target))}")
        if dry_run:
            source.rollback()
            probe_target(target_url, log, roles)
            log("dry_run=true; nothing written")
            return MoveReport(revision=data.revision)
        if any(open_rows.values()) and not allow_open_positions:
            raise MoveRefusedError(
                "open positions or journal trades on the source; close them, pause the "
                "worker, or pass --allow-open-positions"
            )
        with target_lock(target):
            report = load(
                target, target_url, data, kind="move", resume=resume, log=log, roles=roles
            )
        source.rollback()
    return report


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--dry-run", action="store_true", help="report sizes and order only")
    parser.add_argument("--resume", action="store_true", help="continue an interrupted move")
    parser.add_argument("--allow-open-positions", action="store_true")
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
        )
    except MoveRefusedError as exc:
        print(f"refused: {exc}")
        return 2
    except Exception as exc:
        # psycopg, SQLAlchemy (Alembic) and other errors: class and SQLSTATE only.
        print(f"failed: {describe_error(exc)}")
        return 1
    for problem in report.problems:
        print(f"problem: {problem}")
    return 0 if report.ok or args.dry_run else 1


if __name__ == "__main__":
    raise SystemExit(main())
