"""Alembic migration environment.

Resolves the database URL from ``ALEMBIC_DATABASE_URL`` (useful for offline
SQLite autogeneration in CI) or, failing that, from application settings. On
PostgreSQL, migrations run with bounded ``lock_timeout`` / ``statement_timeout``
(see ``timeouts.py``). Imports
the ORM models so ``--autogenerate`` can diff against ``Base.metadata``.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
from app.db import models as _models  # noqa: F401  (import registers tables)
from app.db.base import Base
from app.db.migrations.timeouts import (
    apply_migration_timeouts,
    migration_timeout_statements,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    return os.environ.get("ALEMBIC_DATABASE_URL") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        url = _database_url()
        dialect = "postgresql" if url.startswith(("postgres", "postgresql")) else ""
        for statement in migration_timeout_statements(dialect):
            context.execute(statement)
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            # Audit #7: bound lock waits and statement runtime for deploy migrations.
            apply_migration_timeouts(connection)
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
