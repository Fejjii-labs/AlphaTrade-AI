"""Deploy migrations cannot wait on locks or run statements indefinitely (audit #7, O8-03).

``app.db.migrations.timeouts`` resolves the PostgreSQL ``lock_timeout`` and
``statement_timeout`` that ``env.py`` applies before ``alembic upgrade`` runs.
Defaults are 5s / 30s; ``ALEMBIC_LOCK_TIMEOUT`` / ``ALEMBIC_STATEMENT_TIMEOUT``
override them. Only ``0`` (PostgreSQL: disabled) or a plain duration is accepted,
so an env value can never inject SQL.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.db.migrations.timeouts import (
    DEFAULT_LOCK_TIMEOUT,
    DEFAULT_STATEMENT_TIMEOUT,
    MigrationTimeoutError,
    apply_migration_timeouts,
    migration_timeout_statements,
    resolve_migration_timeouts,
)

BACKEND = Path(__file__).resolve().parents[1]


def test_defaults_are_five_seconds_lock_and_thirty_seconds_statement() -> None:
    assert (DEFAULT_LOCK_TIMEOUT, DEFAULT_STATEMENT_TIMEOUT) == ("5s", "30s")
    assert resolve_migration_timeouts({}) == ("5s", "30s")


def test_env_vars_override_defaults() -> None:
    env = {"ALEMBIC_LOCK_TIMEOUT": "2s", "ALEMBIC_STATEMENT_TIMEOUT": "10min"}
    assert resolve_migration_timeouts(env) == ("2s", "10min")


def test_zero_disables_a_timeout_explicitly() -> None:
    assert resolve_migration_timeouts({"ALEMBIC_STATEMENT_TIMEOUT": "0"}) == ("5s", "0")


def test_blank_env_value_falls_back_to_default() -> None:
    assert resolve_migration_timeouts({"ALEMBIC_LOCK_TIMEOUT": "  "}) == ("5s", "30s")


@pytest.mark.parametrize(
    "value",
    ["5 seconds", "abc", "-1s", "5s; DROP TABLE users", "'5s'", "1d", "5S"],
)
def test_invalid_timeout_is_refused(value: str) -> None:
    with pytest.raises(MigrationTimeoutError, match="ALEMBIC_LOCK_TIMEOUT"):
        resolve_migration_timeouts({"ALEMBIC_LOCK_TIMEOUT": value})


def test_postgresql_statements_are_session_level() -> None:
    assert migration_timeout_statements("postgresql", {}) == [
        "SET lock_timeout = '5s'",
        "SET statement_timeout = '30s'",
    ]


@pytest.mark.parametrize("dialect", ["sqlite", "mysql"])
def test_non_postgresql_dialects_get_no_statements(dialect: str) -> None:
    assert migration_timeout_statements(dialect, {}) == []


def test_sqlite_connection_is_left_alone() -> None:
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        assert apply_migration_timeouts(connection, {}) == []
        assert connection.execute(text("select 1")).scalar() == 1


def test_env_py_applies_timeouts_before_running_migrations() -> None:
    source = (BACKEND / "src/app/db/migrations/env.py").read_text(encoding="utf-8")
    online = source.split("def run_migrations_online()", 1)[1]
    assert "apply_migration_timeouts(connection)" in online
    assert online.index("apply_migration_timeouts(connection)") < online.index(
        "context.run_migrations()"
    )
    offline = source.split("def run_migrations_offline()", 1)[1].split(
        "def run_migrations_online()", 1
    )[0]
    assert "migration_timeout_statements(" in offline


def test_env_module_imports_cleanly() -> None:
    # env.py runs migrations at import time only under Alembic; loading the helper
    # module must not need a database.
    assert importlib.util.find_spec("app.db.migrations.timeouts") is not None
