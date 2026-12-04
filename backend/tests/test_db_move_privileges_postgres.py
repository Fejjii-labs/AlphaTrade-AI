"""Data API privilege revoke and check (database move kit) on the local fixture database.

Every test runs inside one transaction that is rolled back: the roles, the schema and the
default privileges it creates never exist outside that transaction, and ``public`` is not
touched. Loopback PostgreSQL only.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from sqlalchemy.engine import make_url

from app.operations import db_move
from tests.support.postgres_persistence import POSTGRES_URL, requires_postgres

pytestmark = requires_postgres

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class Kit:
    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        tag = uuid.uuid4().hex[:10]
        self.conn = conn
        self.schema = f"move_acl_{tag}"
        self.api = f"move_acl_api_{tag}"
        self.owner = f"move_acl_owner_{tag}"
        self.mover = f"move_acl_mover_{tag}"
        for role in (self.api, self.owner, self.mover):
            conn.execute(f'CREATE ROLE "{role}" NOLOGIN')
        conn.execute(f'CREATE SCHEMA "{self.schema}"')
        conn.execute(f'CREATE TABLE "{self.schema}".t (a integer, b text)')

    def grants(self) -> int:
        return db_move.public_api_privileges(self.conn, [self.api], schema=self.schema)[self.api]

    def revoke(self) -> list[str]:
        return db_move.revoke_public_api(self.conn, [self.api], schema=self.schema)

    def can_select(self, table: str, column: str | None = None) -> bool:
        if column is None:
            row = self.conn.execute(
                "SELECT has_table_privilege(%s, %s, 'SELECT')",
                (self.api, f"{self.schema}.{table}"),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT has_column_privilege(%s, %s, %s, 'SELECT')",
                (self.api, f"{self.schema}.{table}", column),
            ).fetchone()
        return bool(row and row[0])


@pytest.fixture
def kit() -> Iterator[Kit]:
    url = make_url(POSTGRES_URL).set(drivername="postgresql")
    if url.host not in _LOOPBACK:
        pytest.skip("privilege tests only run against a loopback PostgreSQL")
    conn = psycopg.connect(url.render_as_string(hide_password=False), connect_timeout=5)
    try:
        yield Kit(conn)
    finally:
        conn.rollback()  # drops the roles, schema and default privileges created above
        conn.close()


def test_global_default_privileges_are_counted_and_revoked(kit: Kit) -> None:
    for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
        kit.conn.execute(f'ALTER DEFAULT PRIVILEGES GRANT ALL ON {kind} TO "{kit.api}"')
    rows = kit.conn.execute(
        "SELECT count(*) FROM pg_default_acl WHERE defaclnamespace = 0 "
        "AND defaclrole = current_user::regrole"
    ).fetchone()
    assert rows is not None and rows[0] == 3
    assert kit.grants() >= 3  # the post-move check fails on these

    assert kit.revoke() == [kit.api]

    assert kit.grants() == 0
    kit.conn.execute(f'CREATE TABLE "{kit.schema}".later (a integer)')
    assert not kit.can_select("later")
    assert kit.grants() == 0


def test_schema_default_privileges_are_still_revoked(kit: Kit) -> None:
    kit.conn.execute(
        f'ALTER DEFAULT PRIVILEGES IN SCHEMA "{kit.schema}" GRANT SELECT ON TABLES TO "{kit.api}"'
    )
    kit.conn.execute(f'CREATE TABLE "{kit.schema}".granted (a integer)')
    assert kit.can_select("granted")
    assert kit.grants() == 2  # the default row and the table it produced

    kit.revoke()

    assert kit.grants() == 0
    assert not kit.can_select("granted")


def test_column_level_grants_are_counted_and_revoked(kit: Kit) -> None:
    kit.conn.execute(f'GRANT SELECT (a), UPDATE (b) ON "{kit.schema}".t TO "{kit.api}"')
    assert kit.can_select("t", "a") and not kit.can_select("t")
    assert kit.grants() == 2  # no table-level grant exists: only the column check sees these

    kit.revoke()

    assert kit.grants() == 0
    assert not kit.can_select("t", "a")


def test_default_privileges_of_a_role_the_session_can_act_as_are_revoked(kit: Kit) -> None:
    kit.conn.execute(
        f'ALTER DEFAULT PRIVILEGES FOR ROLE "{kit.owner}" GRANT SELECT ON TABLES TO "{kit.api}"'
    )
    kit.conn.execute(
        f'ALTER DEFAULT PRIVILEGES FOR ROLE "{kit.owner}" IN SCHEMA "{kit.schema}" '
        f'GRANT USAGE ON SEQUENCES TO "{kit.api}"'
    )
    assert kit.grants() == 2

    kit.revoke()

    assert kit.grants() == 0
    assert db_move.unmanaged_default_grants(kit.conn, [kit.api], schema=kit.schema) == 0


def test_default_privileges_of_another_owner_are_reported_not_failed(kit: Kit) -> None:
    """A session that cannot act as the owner (Supabase: ``supabase_admin``) cannot change
    its default privileges; they are reported and the session's own are still removed."""
    conn = kit.conn
    conn.execute(f'ALTER SCHEMA "{kit.schema}" OWNER TO "{kit.mover}"')
    conn.execute(f'ALTER TABLE "{kit.schema}".t OWNER TO "{kit.mover}"')
    conn.execute(
        f'ALTER DEFAULT PRIVILEGES FOR ROLE "{kit.owner}" GRANT SELECT ON TABLES TO "{kit.api}"'
    )
    conn.execute(
        f'ALTER DEFAULT PRIVILEGES FOR ROLE "{kit.mover}" GRANT SELECT ON TABLES TO "{kit.api}"'
    )
    conn.execute(f'GRANT SELECT (a) ON "{kit.schema}".t TO "{kit.api}"')
    conn.execute(f'SET LOCAL ROLE "{kit.mover}"')  # not a superuser, not a member of owner

    assert kit.grants() == 2  # its own global default and the column grant
    assert db_move.unmanaged_default_grants(conn, [kit.api], schema=kit.schema) == 1

    kit.revoke()

    assert kit.grants() == 0
    assert db_move.unmanaged_default_grants(conn, [kit.api], schema=kit.schema) == 1


def test_absent_roles_are_skipped(kit: Kit) -> None:
    missing = f"{kit.api}_missing"
    assert db_move.revoke_public_api(kit.conn, [missing], schema=kit.schema) == []
    assert db_move.public_api_privileges(kit.conn, [missing], schema=kit.schema) == {}
    assert db_move.unmanaged_default_grants(kit.conn, [missing], schema=kit.schema) == 0
