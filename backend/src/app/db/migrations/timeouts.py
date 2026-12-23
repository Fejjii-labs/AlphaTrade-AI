"""Bounded lock and statement waits for Alembic migrations (audit #7, O8-03).

A deploy migration that waits for a lock queues every query behind it, and one
that runs for minutes holds its locks for minutes. ``env.py`` therefore sets
PostgreSQL ``lock_timeout`` (default ``5s``) and ``statement_timeout`` (default
``30s``) on the migration connection before running migrations, so a blocked or
runaway migration fails fast and the deploy stops instead of stalling the app.

Override with ``ALEMBIC_LOCK_TIMEOUT`` / ``ALEMBIC_STATEMENT_TIMEOUT`` (``0``
disables a limit, for a reviewed long migration such as a large backfill). The
settings are session-level ``SET`` so they survive Alembic autocommit blocks
(``CREATE INDEX CONCURRENTLY``). SQLite and other dialects are left alone.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

from sqlalchemy.engine import Connection

DEFAULT_LOCK_TIMEOUT = "5s"
DEFAULT_STATEMENT_TIMEOUT = "30s"
LOCK_TIMEOUT_ENV = "ALEMBIC_LOCK_TIMEOUT"
STATEMENT_TIMEOUT_ENV = "ALEMBIC_STATEMENT_TIMEOUT"

_TIMEOUT = re.compile(r"^(?:0|[1-9][0-9]*(?:ms|s|min|h)?)$")


class MigrationTimeoutError(ValueError):
    """A timeout env var is not a plain PostgreSQL duration."""


def _resolve(environ: Mapping[str, str], name: str, default: str) -> str:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    if not _TIMEOUT.match(raw):
        raise MigrationTimeoutError(
            f"{name}={raw!r} is not a duration like '5s', '500ms', '2min' or '0'"
        )
    return raw


def resolve_migration_timeouts(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Return ``(lock_timeout, statement_timeout)`` from ``environ`` (default ``os.environ``)."""
    env = os.environ if environ is None else environ
    return (
        _resolve(env, LOCK_TIMEOUT_ENV, DEFAULT_LOCK_TIMEOUT),
        _resolve(env, STATEMENT_TIMEOUT_ENV, DEFAULT_STATEMENT_TIMEOUT),
    )


def migration_timeout_statements(
    dialect_name: str, environ: Mapping[str, str] | None = None
) -> list[str]:
    """SQL that bounds migration waits on ``dialect_name`` (empty off PostgreSQL)."""
    if dialect_name != "postgresql":
        return []
    lock_timeout, statement_timeout = resolve_migration_timeouts(environ)
    return [
        f"SET lock_timeout = '{lock_timeout}'",
        f"SET statement_timeout = '{statement_timeout}'",
    ]


def apply_migration_timeouts(
    connection: Connection, environ: Mapping[str, str] | None = None
) -> list[str]:
    """Apply the timeouts on an open migration ``connection``; return the SQL run."""
    statements = migration_timeout_statements(connection.dialect.name, environ)
    for statement in statements:
        connection.exec_driver_sql(statement)
    return statements
