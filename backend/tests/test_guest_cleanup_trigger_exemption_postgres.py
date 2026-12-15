"""Guest sandbox cleanup as a database role with no special privileges (c2guestcleanup001).

Staging logged ``guest_demo_cleanup_failed {"error": "ProgrammingError"}`` on every pass:
cleanup ran ``SET LOCAL session_replication_role = replica`` and the managed role may not set
it. These tests create a throwaway non-superuser role, migrate a private schema with Alembic
and prove that cleanup now works for that role while real organizations stay protected.

Needs ``GUEST_CLEANUP_POSTGRES_URL`` or the suite's fixture URL, on a loopback host. Only a
private schema is written; the schema and the role are dropped afterwards.
"""

from __future__ import annotations

import importlib.util
import os
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.db import guest_sandbox_delete_guard as guard
from app.db.base import Base
from app.db.models import (
    ExecutionReceipt,
    Membership,
    Organization,
    StrategyLifecycleEvent,
    User,
    UserStrategy,
    UserStrategyVersion,
)
from app.providers.qdrant import InMemoryVectorStore
from app.schemas.common import MembershipRole
from app.schemas.trade_plan import PlanOperation
from app.services.guest_demo_seed import seed_guest_sandbox
from app.services.guest_demo_service import _scope_clause, delete_sandboxes
from app.workers.guest_demo_cleanup import GuestDemoCleanupCycle
from tests.support.alembic_heads import (
    MIGRATIONS_DIR,
    alembic_ancestry,
    alembic_script_directory,
    assert_down_revision_chain,
    single_alembic_head,
)
from tests.support.postgres_template import fixture_postgres_url

_PARENT = "c1applyreq001"
_REVISION = "c2guestcleanup001"
_MIGRATION = "c2guestcleanup001_guest_sandbox_delete_guard.py"
_HISTORY_MARKER = "alphatrade_immutable_history:strategy_lifecycle_events:DELETE"
_VERSION_MARKER = "alphatrade_strategy_version_immutable:user_strategy_versions:DELETE"

URL = os.environ.get("GUEST_CLEANUP_POSTGRES_URL") or fixture_postgres_url() or ""
requires_database = pytest.mark.skipif(
    not URL, reason="Set GUEST_CLEANUP_POSTGRES_URL (or the fixture URL) to a loopback PostgreSQL"
)


@dataclass
class World:
    """One Alembic-migrated private schema, its owner engine and a non-superuser engine."""

    owner: Engine
    limited: Engine
    config: Config
    alembic_url: str
    functions_before: dict[str, str]
    admin: Engine
    schema: str
    role: str

    @property
    def guard_statement(self) -> str:
        """GUARD_STATEMENT as installed in this schema (the schema is spelled out)."""
        return guard.GUARD_STATEMENT.replace("@SCHEMA@", self.schema)

    def limited_factory(self) -> sessionmaker[Session]:
        return sessionmaker(bind=self.limited, expire_on_commit=False)


def _settings() -> Settings:
    return Settings(
        environment="local",
        provider_mode="mock",
        market_data_provider="mock",
        guest_demo_enabled=True,
    )


def _trigger_functions(engine: Engine) -> dict[str, str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT p.proname, pg_get_functiondef(p.oid) FROM pg_proc p "
                "WHERE p.pronamespace = current_schema()::regnamespace "
                "AND p.prorettype = 'trigger'::regtype"
            )
        ).all()
    return {str(name): str(definition) for name, definition in rows}


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(connection.scalar(text("SELECT version_num FROM alembic_version")))


def _restore_env(name: str, previous: str | None) -> None:
    if previous is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = previous


@pytest.fixture(scope="module")
def world() -> Iterator[World]:
    base = make_url(URL)
    assert base.host in {"localhost", "127.0.0.1", "::1"}
    schema = "guest_cleanup_" + uuid.uuid4().hex
    role = "guest_cleanup_role_" + uuid.uuid4().hex[:12]
    password = secrets.token_hex(16)
    isolated = base.update_query_dict({"options": f"-csearch_path={schema}"})
    admin = create_engine(base, poolclass=NullPool, future=True)
    owner = create_engine(isolated, poolclass=NullPool, future=True)
    limited = create_engine(
        isolated.set(username=role, password=password), poolclass=NullPool, future=True
    )
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    alembic_url = isolated.render_as_string(hide_password=False)
    previous = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = alembic_url
    role_created = False
    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        command.upgrade(config, _PARENT)
        functions_before = _trigger_functions(owner)
        command.upgrade(config, "head")
        _restore_env("ALEMBIC_DATABASE_URL", previous)
        with admin.begin() as connection:
            try:
                connection.execute(
                    text(
                        f'CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
                        f"NOREPLICATION NOBYPASSRLS PASSWORD '{password}'"
                    )
                )
            except ProgrammingError:
                pytest.skip("the fixture role may not create a database role")
            role_created = True
            _grant_limited(connection, schema, role)
        yield World(owner, limited, config, alembic_url, functions_before, admin, schema, role)
    finally:
        _restore_env("ALEMBIC_DATABASE_URL", previous)
        owner.dispose()
        limited.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            if role_created:
                connection.execute(text(f'DROP OWNED BY "{role}"'))
                connection.execute(text(f'DROP ROLE "{role}"'))
        admin.dispose()


def _seeded_organization(world: World, *, guest: bool, expires_in_hours: int | None) -> uuid.UUID:
    """A committed organization with the full demo data set (strategies, versions, history)."""
    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    with Session(world.owner) as session:
        session.add(
            Organization(
                id=org_id,
                name=f"{'Guest demo' if guest else 'Real org'} {org_id.hex[:8]}",
                is_guest_sandbox=guest,
                guest_expires_at=(
                    None if expires_in_hours is None else now + timedelta(hours=expires_in_hours)
                ),
            )
        )
        session.add(
            User(
                id=user_id,
                email=f"u-{user_id.hex[:10]}@guest-demo.example",
                hashed_password="!x",
                email_verified=True,
            )
        )
        session.flush()
        session.add(Membership(user_id=user_id, organization_id=org_id, role=MembershipRole.OWNER))
        session.flush()
        seed_guest_sandbox(session, _settings(), organization_id=org_id, user_id=user_id, now=now)
        session.commit()
    return org_id


def _grant_limited(connection: Connection, schema: str, role: str) -> None:
    connection.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
    connection.execute(
        text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "{schema}" TO "{role}"')
    )


def _row_counts(engine: Engine, organization_id: uuid.UUID) -> dict[str, int]:
    """Rows per table that belong to the organization (plus its strategy versions)."""
    counts: dict[str, int] = {}
    # After a downgrade, tables added by later revisions are not in the schema.
    present = set(inspect(engine).get_table_names())
    with Session(engine) as session:
        for table in Base.metadata.sorted_tables:
            if "organization_id" in table.c and table.name in present:
                count = session.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.c.organization_id == organization_id)
                )
                if count:
                    counts[table.name] = int(count)
        versions = session.scalar(
            select(func.count())
            .select_from(UserStrategyVersion)
            .join(UserStrategy, UserStrategy.id == UserStrategyVersion.strategy_id)
            .where(UserStrategy.organization_id == organization_id)
        )
        if versions:
            counts["user_strategy_versions"] = int(versions)
        if session.get(Organization, organization_id) is not None:
            counts["organizations"] = 1
        members = session.scalar(
            select(func.count())
            .select_from(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.organization_id == organization_id)
        )
        if members:
            counts["users"] = int(members)
    return counts


def _run_cleanup(world: World, store: InMemoryVectorStore | None = None) -> str:
    cycle = GuestDemoCleanupCycle(
        _settings(), session_factory=world.limited_factory(), store=store or InMemoryVectorStore()
    )
    return cycle().status


def _load_migration() -> Any:
    path = Path(MIGRATIONS_DIR) / "versions" / _MIGRATION
    spec = importlib.util.spec_from_file_location(_MIGRATION, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_follows_its_parent_on_a_single_head() -> None:
    script = alembic_script_directory()
    assert_down_revision_chain(script, (_REVISION, _PARENT))
    assert _REVISION in alembic_ancestry(single_alembic_head(script))


def test_migration_sql_is_the_fixed_copy_of_the_module() -> None:
    migration = _load_migration()
    assert guard.install_statements() == migration._UPGRADE_SQL
    assert guard.uninstall_statements() == migration._DOWNGRADE_SQL


@requires_database
def test_non_superuser_role_cannot_set_session_replication_role(world: World) -> None:
    """The staging failure: the statement the old cleanup ran raises ProgrammingError."""
    with Session(world.limited) as session:
        with pytest.raises(ProgrammingError, match="permission denied"):
            session.execute(text("SET LOCAL session_replication_role = replica"))
        session.rollback()


@requires_database
def test_expired_sandbox_is_removed_completely_and_nothing_else_is_touched(world: World) -> None:
    expired = _seeded_organization(world, guest=True, expires_in_hours=-1)
    unexpired = _seeded_organization(world, guest=True, expires_in_hours=23)
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    before_expired = _row_counts(world.owner, expired)
    before_unexpired = _row_counts(world.owner, unexpired)
    before_real = _row_counts(world.owner, real)
    for protected in ("strategy_lifecycle_events", "user_strategy_versions"):
        assert before_expired[protected] > 0 and before_real[protected] > 0

    assert _run_cleanup(world) == "ok"

    assert _row_counts(world.owner, expired) == {}
    assert _row_counts(world.owner, unexpired) == before_unexpired
    assert _row_counts(world.owner, real) == before_real
    assert _run_cleanup(world) == "idle"


@requires_database
def test_real_organization_history_still_refuses_delete(world: World) -> None:
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    before = _row_counts(world.owner, real)
    versions_of_real = select(UserStrategy.id).where(UserStrategy.organization_id == real)
    # The trigger refuses the limited role and the schema owner alike.
    for engine in (world.limited, world.owner):
        with Session(engine) as session:
            with pytest.raises(DBAPIError, match=_HISTORY_MARKER):
                session.execute(
                    StrategyLifecycleEvent.__table__.delete().where(
                        StrategyLifecycleEvent.organization_id == real
                    )
                )
            session.rollback()
            with pytest.raises(DBAPIError, match=_VERSION_MARKER):
                session.execute(
                    UserStrategyVersion.__table__.delete().where(
                        UserStrategyVersion.strategy_id.in_(versions_of_real)
                    )
                )
            session.rollback()
    # Cleanup refuses an id that is not a guest sandbox before it deletes anything.
    with Session(world.limited) as session:
        assert delete_sandboxes(session, [real]).organizations_deleted == 0
        session.commit()
    assert _row_counts(world.owner, real) == before


@requires_database
def test_guest_history_still_refuses_update(world: World) -> None:
    guest = _seeded_organization(world, guest=True, expires_in_hours=23)
    with Session(world.limited) as session:
        with pytest.raises(DBAPIError, match="alphatrade_immutable_history"):
            session.execute(
                StrategyLifecycleEvent.__table__.update()
                .where(StrategyLifecycleEvent.organization_id == guest)
                .values(organization_id=uuid.uuid4())
            )
        session.rollback()


@requires_database
def test_guest_flag_cannot_be_changed_after_insert(world: World) -> None:
    """A real organization can never be turned into a deletable sandbox."""
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    guest = _seeded_organization(world, guest=True, expires_in_hours=23)
    flip = text("UPDATE organizations SET is_guest_sandbox = :flag WHERE id = :id")
    for engine in (world.limited, world.owner):
        for org_id, flag in ((real, True), (guest, False)):
            with Session(engine) as session:
                with pytest.raises(DBAPIError, match=guard.FLAG_MARKER):
                    session.execute(flip, {"flag": flag, "id": org_id})
                session.rollback()
    # Other columns stay writable, including the sandbox expiry.
    with Session(world.limited) as session:
        session.execute(
            text("UPDATE organizations SET guest_expires_at = now() WHERE id = :id"), {"id": guest}
        )
        session.execute(
            text("UPDATE organizations SET name = 'Renamed' WHERE id = :id"), {"id": real}
        )
        session.commit()
    with Session(world.limited) as session:
        with pytest.raises(DBAPIError, match=_HISTORY_MARKER):
            session.execute(
                StrategyLifecycleEvent.__table__.delete().where(
                    StrategyLifecycleEvent.organization_id == real
                )
            )
        session.rollback()


@requires_database
def test_every_delete_trigger_on_a_cleanup_table_carries_the_guard(world: World) -> None:
    """A new DELETE-refusing trigger must join GUARDED_TRIGGER_FUNCTIONS (new migration)."""
    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    cleanup_tables = {
        table.name
        for table in Base.metadata.sorted_tables
        if _scope_clause(table, [org_id], [user_id]) is not None
    }
    with world.owner.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname, p.proname, p.prosrc FROM pg_trigger t "
                "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid "
                "WHERE NOT t.tgisinternal AND (t.tgtype & 8) <> 0 "
                "AND c.relnamespace = current_schema()::regnamespace"
            )
        ).all()
    on_cleanup_tables = [(table, name, src) for table, name, src in rows if table in cleanup_tables]
    assert {"strategy_lifecycle_events", "user_strategy_versions"} <= {
        table for table, _name, _src in on_cleanup_tables
    }
    unguarded = sorted(
        {name for _table, name, src in on_cleanup_tables if world.guard_statement not in src}
    )
    assert unguarded == []
    assert {name for _table, name, _src in on_cleanup_tables} == set(
        guard.GUARDED_TRIGGER_FUNCTIONS
    )
    # Each guarded table resolves an organization (own column, or through its parent) or is
    # deliberately fail-closed: its rows are never deletable, not even for a sandbox.
    columns = {table.name: set(table.c.keys()) for table in Base.metadata.sorted_tables}
    for table, _name, _src in on_cleanup_tables:
        resolves = (
            "organization_id" in columns[table]
            or table in guard.RESOLVED_VIA_PARENT
            or table in guard.FAIL_CLOSED_TABLES
        )
        assert resolves, f"{table}: add it to RESOLVED_VIA_PARENT or FAIL_CLOSED_TABLES"


@requires_database
def test_helper_and_trigger_functions_pin_search_path(world: World) -> None:
    functions = _trigger_functions(world.owner)
    with world.owner.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT p.proname, p.proconfig FROM pg_proc p "
                "WHERE p.pronamespace = current_schema()::regnamespace AND p.proname = ANY(:names)"
            ),
            {
                "names": [
                    guard.HELPER_FUNCTION,
                    guard.FLAG_FUNCTION,
                    guard.REASSIGN_FUNCTION,
                ]
            },
        ).all()
    assert len(rows) == 3
    assert guard.FLAG_FUNCTION in functions and guard.REASSIGN_FUNCTION in functions
    for name, config in rows:
        assert config and any(
            str(item).startswith("search_path=pg_catalog") and str(item).endswith("pg_temp")
            for item in config
        ), name


@requires_database
def test_temp_table_shadows_cannot_make_real_history_deletable(world: World) -> None:
    """A role that shadows the lookup tables with temp tables still cannot delete real rows."""
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    before = _row_counts(world.owner, real)
    with Session(world.owner) as session:
        strategy_ids = list(
            session.scalars(select(UserStrategy.id).where(UserStrategy.organization_id == real))
        )
    assert strategy_ids
    for engine in (world.limited, world.owner):
        with Session(engine) as session:
            session.execute(
                text("CREATE TEMP TABLE organizations (id uuid, is_guest_sandbox boolean)")
            )
            session.execute(
                text("CREATE TEMP TABLE user_strategies (id uuid, organization_id uuid)")
            )
            session.execute(
                text("CREATE TEMP TABLE execution_receipts (id uuid, organization_id uuid)")
            )
            session.execute(text("INSERT INTO organizations VALUES (:org, true)"), {"org": real})
            for strategy_id in strategy_ids:
                session.execute(
                    text("INSERT INTO user_strategies VALUES (:id, :org)"),
                    {"id": strategy_id, "org": real},
                )
            with pytest.raises(DBAPIError, match=_HISTORY_MARKER):
                session.execute(
                    StrategyLifecycleEvent.__table__.delete().where(
                        StrategyLifecycleEvent.organization_id == real
                    )
                )
            session.rollback()
        with Session(engine) as session:
            session.execute(
                text("CREATE TEMP TABLE organizations (id uuid, is_guest_sandbox boolean)")
            )
            session.execute(
                text("CREATE TEMP TABLE user_strategies (id uuid, organization_id uuid)")
            )
            session.execute(text("INSERT INTO organizations VALUES (:org, true)"), {"org": real})
            for strategy_id in strategy_ids:
                session.execute(
                    text("INSERT INTO user_strategies VALUES (:id, :org)"),
                    {"id": strategy_id, "org": real},
                )
            with pytest.raises(DBAPIError, match=_VERSION_MARKER):
                session.execute(
                    UserStrategyVersion.__table__.delete().where(
                        UserStrategyVersion.strategy_id.in_(strategy_ids)
                    )
                )
            session.rollback()
    assert _row_counts(world.owner, real) == before


@requires_database
def test_strategy_parent_cannot_move_to_or_from_a_sandbox(world: World) -> None:
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    guest = _seeded_organization(world, guest=True, expires_in_hours=23)
    before = _row_counts(world.owner, real)
    move = text("UPDATE user_strategies SET organization_id = :to WHERE organization_id = :frm")
    for engine in (world.limited, world.owner):
        for frm, to in ((real, guest), (guest, real)):
            with Session(engine) as session:
                with pytest.raises(DBAPIError, match=guard.REASSIGN_MARKER):
                    session.execute(move, {"frm": frm, "to": to})
                session.rollback()
    # The real strategy versions are still protected, and other updates still work.
    versions_of_real = select(UserStrategy.id).where(UserStrategy.organization_id == real)
    with Session(world.limited) as session:
        with pytest.raises(DBAPIError, match=_VERSION_MARKER):
            session.execute(
                UserStrategyVersion.__table__.delete().where(
                    UserStrategyVersion.strategy_id.in_(versions_of_real)
                )
            )
        session.rollback()
        session.execute(
            text("UPDATE user_strategies SET organization_id = organization_id WHERE true")
        )
        session.commit()
    assert _row_counts(world.owner, real) == before


@requires_database
def test_reassign_guard_is_installed_on_both_parents_and_works_on_a_scratch_table(
    world: World,
) -> None:
    """execution_receipts needs a command graph to fill, so the function is also run on a copy."""
    with world.owner.connect() as connection:
        installed = {
            str(table): str(name)
            for table, name in connection.execute(
                text(
                    "SELECT c.relname, t.tgname FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid = t.tgrelid "
                    "WHERE NOT t.tgisinternal "
                    "AND c.relnamespace = current_schema()::regnamespace "
                    "AND t.tgname = ANY(:names)"
                ),
                {"names": list(guard.REASSIGN_TRIGGERS.values())},
            )
        }
    assert installed == guard.REASSIGN_TRIGGERS
    real, guest, other = (
        _seeded_organization(world, guest=g, expires_in_hours=None) for g in (False, True, False)
    )
    with world.owner.begin() as connection:
        connection.execute(text("CREATE TABLE scratch_parent (id int, organization_id uuid)"))
        connection.execute(text("GRANT ALL ON scratch_parent TO CURRENT_USER"))
        connection.execute(
            text(
                "CREATE TRIGGER scratch_reassign BEFORE UPDATE OF organization_id "
                f"ON scratch_parent FOR EACH ROW EXECUTE FUNCTION {guard.REASSIGN_FUNCTION}()"
            )
        )
        connection.execute(
            text("INSERT INTO scratch_parent VALUES (1, :a), (2, :b)"), {"a": real, "b": guest}
        )
    try:
        for frm, to in ((real, guest), (guest, real)):
            with world.owner.connect() as connection:
                with pytest.raises(DBAPIError, match=guard.REASSIGN_MARKER):
                    connection.execute(
                        text(
                            "UPDATE scratch_parent SET organization_id = :to "
                            "WHERE organization_id = :frm"
                        ),
                        {"frm": frm, "to": to},
                    )
                connection.rollback()
        with world.owner.begin() as connection:  # two real organizations: allowed
            connection.execute(
                text(
                    "UPDATE scratch_parent SET organization_id = :to WHERE organization_id = :frm"
                ),
                {"frm": real, "to": other},
            )
    finally:
        with world.owner.begin() as connection:
            connection.execute(text("DROP TABLE scratch_parent"))


@requires_database
def test_a_same_named_helper_in_the_callers_own_schema_is_never_called(world: World) -> None:
    """A role owning a schema named after itself (first in "$user", ...) cannot bypass the guard."""
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    before = _row_counts(world.owner, real)
    with world.admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{world.role}" AUTHORIZATION "{world.role}"'))
    try:
        with Session(world.limited) as session:
            session.execute(
                text(
                    f'CREATE FUNCTION "{world.role}".{guard.HELPER_FUNCTION}(text, jsonb) '
                    "RETURNS boolean LANGUAGE sql AS 'SELECT true'"
                )
            )
            session.execute(text(f'SET search_path = "$user", "{world.schema}", pg_catalog'))
            with pytest.raises(DBAPIError, match=_HISTORY_MARKER):
                session.execute(
                    StrategyLifecycleEvent.__table__.delete().where(
                        StrategyLifecycleEvent.organization_id == real
                    )
                )
            session.rollback()
    finally:
        with world.admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{world.role}" CASCADE'))
    assert _row_counts(world.owner, real) == before


@requires_database
def test_installing_the_guards_fails_when_a_trigger_function_is_missing(world: World) -> None:
    empty = "guest_cleanup_empty_" + uuid.uuid4().hex[:12]
    with world.admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{empty}"'))
    try:
        with world.admin.connect() as connection:
            connection.execute(text(f'SET search_path = "{empty}"'))
            with pytest.raises(DBAPIError, match="missing trigger function"):
                connection.exec_driver_sql(guard._ADD_GUARDS_SQL)
            connection.rollback()
    finally:
        with world.admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{empty}" CASCADE'))


@requires_database
def test_a_real_receipt_cannot_be_moved_to_a_sandbox(world: World) -> None:
    """Uses a real execution_receipts row. The command graph is skipped by inserting the row
    with replication-role triggers off (needs a superuser); the update runs with triggers on."""
    real = _seeded_organization(world, guest=False, expires_in_hours=None)
    guest = _seeded_organization(world, guest=True, expires_in_hours=23)
    receipt_id = uuid.uuid4()
    with world.owner.begin() as connection:
        if not connection.scalar(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        ):
            pytest.skip("needs a superuser to insert a receipt without its command graph")
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        connection.execute(
            ExecutionReceipt.__table__.insert().values(
                id=receipt_id,
                command_id=uuid.uuid4(),
                operation=PlanOperation.SUBMIT_ENTRY,
                organization_id=real,
                user_id=uuid.uuid4(),
                account_id=uuid.uuid4(),
            )
        )
    try:
        move = text("UPDATE execution_receipts SET organization_id = :to WHERE id = :id")
        for engine in (world.limited, world.owner):
            with Session(engine) as session:
                with pytest.raises(DBAPIError, match=guard.REASSIGN_MARKER):
                    session.execute(move, {"to": guest, "id": receipt_id})
                session.rollback()
        with world.owner.connect() as connection:
            owner_org = connection.scalar(
                text("SELECT organization_id FROM execution_receipts WHERE id = :id"),
                {"id": receipt_id},
            )
        assert owner_org == real
    finally:
        with world.owner.begin() as connection:
            connection.execute(text("SET LOCAL session_replication_role = replica"))
            connection.execute(
                text("DELETE FROM execution_receipts WHERE id = :id"), {"id": receipt_id}
            )


@requires_database
def test_create_all_schema_guards_the_functions_that_exist_without_failing() -> None:
    """The create_all path (install_historical_immutability) does not create every guarded
    function; it must guard the ones it has and not raise, unlike the strict migration."""
    base = make_url(URL)
    assert base.host in {"localhost", "127.0.0.1", "::1"}
    schema = "guest_createall_" + uuid.uuid4().hex[:16]
    admin = create_engine(base, poolclass=NullPool, future=True)
    engine = create_engine(
        base.update_query_dict({"options": f"-csearch_path={schema}"}),
        poolclass=NullPool,
        future=True,
    )
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        Base.metadata.create_all(engine)
        functions = _trigger_functions(engine)
        present = [name for name in guard.GUARDED_TRIGGER_FUNCTIONS if name in functions]
        assert "alphatrade_forbid_historical_mutation" in present
        assert len(present) < len(guard.GUARDED_TRIGGER_FUNCTIONS)  # the path is partial
        statement = guard.GUARD_STATEMENT.replace("@SCHEMA@", schema)
        for name in present:
            assert functions[name].count(statement) == 1, name
        with engine.connect() as connection:
            helper = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_proc WHERE proname = :n "
                    "AND pronamespace = current_schema()::regnamespace"
                ),
                {"n": guard.HELPER_FUNCTION},
            )
        assert helper == 1
        # The strict install still refuses a schema that lacks a listed function.
        with engine.connect() as connection:
            with pytest.raises(DBAPIError, match="missing trigger function"):
                connection.exec_driver_sql(guard.install_statements()[-1])
            connection.rollback()
        # Installing again is a no-op.
        with engine.begin() as connection:
            guard.install_guest_sandbox_delete_guard(connection)
        assert _trigger_functions(engine) == functions
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


@requires_database
def test_a_sandbox_that_fails_does_not_hold_back_the_others(world: World) -> None:
    stuck = _seeded_organization(world, guest=True, expires_in_hours=-3)
    fine = _seeded_organization(world, guest=True, expires_in_hours=-1)
    before_stuck = _row_counts(world.owner, stuck)

    class StoreDownForOne(InMemoryVectorStore):
        def delete_document_points(self, collection: str, **kwargs: Any) -> None:
            if kwargs["organization_id"] == stuck:
                raise RuntimeError("qdrant down")

    assert _run_cleanup(world, StoreDownForOne()) == "failed"
    assert _row_counts(world.owner, fine) == {}
    assert _row_counts(world.owner, stuck) == before_stuck
    assert _run_cleanup(world) == "ok"
    assert _row_counts(world.owner, stuck) == {}


@requires_database
def test_downgrade_restores_the_strict_triggers_and_upgrade_applies_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs last: it moves the shared schema to the parent revision and back to head."""
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", world.alembic_url)
    head = single_alembic_head(alembic_script_directory())
    guarded = _trigger_functions(world.owner)
    for name in guard.GUARDED_TRIGGER_FUNCTIONS:
        assert guarded[name].count(world.guard_statement) == 1, name
    expired = _seeded_organization(world, guest=True, expires_in_hours=-1)
    before = _row_counts(world.owner, expired)
    # c6telegramalert001 refuses to downgrade while ``kind = 'alert'`` instruction rows exist
    # (the guest seed has sample alerts); removing them first is its documented step. The
    # table itself is dropped further down by c4telegraminstr001, so it is not in ``kept``.
    with world.owner.begin() as connection:
        connection.execute(text("DELETE FROM telegram_trade_instructions WHERE kind = 'alert'"))
    try:
        command.downgrade(world.config, _PARENT)
        assert _version(world.owner) == _PARENT
        # Every function body is back to what the parent revision had; the extras are gone.
        assert _trigger_functions(world.owner) == world.functions_before
        with world.owner.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_proc WHERE proname = :name "
                        "AND pronamespace = current_schema()::regnamespace"
                    ),
                    {"name": guard.HELPER_FUNCTION},
                )
                == 0
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                        "WHERE t.tgname = :name AND c.relnamespace = current_schema()::regnamespace"
                    ),
                    {"name": guard.FLAG_TRIGGER},
                )
                == 0
            )
        # Without the migration the limited role cannot clean up: the triggers refuse.
        with Session(world.limited) as session:
            with pytest.raises(ProgrammingError, match="alphatrade_immutable_history"):
                delete_sandboxes(session, [expired])
            session.rollback()
        assert _run_cleanup(world) == "failed"
        # Rows in tables the downgrade dropped (later revisions, e.g. the seeded
        # Telegram instruction samples) are gone with their table; every other
        # row must still be there.
        dropped = set(Base.metadata.tables) - set(inspect(world.owner).get_table_names())
        kept = {name: count for name, count in before.items() if name not in dropped}
        assert _row_counts(world.owner, expired) == kept
    finally:
        command.upgrade(world.config, "head")
        # Tables the re-upgrade created again (revisions after the parent) need the grant.
        with world.admin.begin() as connection:
            _grant_limited(connection, world.schema, world.role)
    assert _version(world.owner) == head
    assert _trigger_functions(world.owner) == guarded
    assert _run_cleanup(world) == "ok"
    assert _row_counts(world.owner, expired) == {}
