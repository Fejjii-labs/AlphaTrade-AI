"""Database move and backup kit against real local PostgreSQL databases.

Creates ``alphatrade_move_*_<worker>`` databases and two ``alphatrade_move_*_<worker>``
roles (standing in for Supabase's ``anon`` / ``authenticated``) on the server named
by ``DB_MOVE_TEST_SERVER`` (or the CI fixture URL's server), never the shared test
templates, and drops them after.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import tarfile
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from sqlalchemy.engine import make_url

from app.core.config import Environment, Settings
from app.operations import db_backup, db_move
from app.operations.s3_client import S3Client, S3Config, S3Error, endpoint_allowed

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "master")
ROLES = (f"alphatrade_move_anon_{WORKER}", f"alphatrade_move_auth_{WORKER}")


def _server() -> Any:
    raw = (
        os.environ.get("DB_MOVE_TEST_SERVER")
        or os.environ.get("AT028_POSTGRES_URL")
        or os.environ.get("PHASE1_POSTGRES_URL")
    )
    if not raw:
        pytest.skip("Set DB_MOVE_TEST_SERVER to a disposable local PostgreSQL server URL")
    url = make_url(raw).set(drivername="postgresql")
    if url.host not in _LOOPBACK:
        pytest.skip("db move tests only run against a loopback PostgreSQL")
    return url


def _url(server: Any, name: str) -> str:
    return str(server.set(database=name).render_as_string(hide_password=False))


def _recreate(server: Any, name: str) -> str:
    with psycopg.connect(_url(server, "postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"')
    return _url(server, name)


def _drop(server: Any, name: str) -> None:
    with psycopg.connect(_url(server, "postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


ORG, USER = uuid.uuid4(), uuid.uuid4()
# COPY streams rows in key order, so the child (00...) is emitted before its parent
# (ff...). Postgres checks a foreign key at the end of the COPY statement, so a
# self-reference inside one table loads either way; the cycle across two tables
# is what needs the deferred load (see the control test below).
TOKEN_PARENT = uuid.UUID("ffffffff-0000-4000-8000-000000000001")
TOKEN_CHILD = uuid.UUID("00000000-0000-4000-8000-000000000002")
ACCOUNT, PROPOSAL, REVISION = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
AUDIT_ROWS = 25


def _seed(url: str) -> None:
    """Rows across FK-linked tables, laid out so a naive COPY order would fail:
    a self-referencing child stored before its parent, and the
    trade_proposals <-> trade_plan_revisions cycle."""
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("INSERT INTO organizations (id, name) VALUES (%s, 'Move Org')", (ORG,))
        conn.execute(
            "INSERT INTO users (id, email, hashed_password, role, risk_profile, timezone, "
            "is_active) VALUES (%s, 'move@example.test', 'x', 'trader', 'moderate', 'UTC', true)",
            (USER,),
        )
        conn.execute(
            "INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at, created_at, "
            "updated_at) VALUES (%s, %s, 'parent', now(), now(), now())",
            (TOKEN_PARENT, USER),
        )
        conn.execute(
            "INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at, created_at, "
            "updated_at, replaced_by_id) VALUES (%s, %s, 'child', now(), now(), now(), %s)",
            (TOKEN_CHILD, USER, TOKEN_PARENT),
        )
        # The update also stores the parent tuple after the child on disk, so a
        # physical-order copy would emit the child first too.
        conn.execute(
            "UPDATE refresh_tokens SET token_hash = 'parent2' WHERE id = %s", (TOKEN_PARENT,)
        )
        conn.execute(
            "INSERT INTO execution_accounts (id, organization_id, user_id, name, execution_mode, "
            "account_mode, enabled) VALUES (%s, %s, %s, 'paper', 'PAPER', 'NET', true)",
            (ACCOUNT, ORG, USER),
        )
        conn.execute(
            "INSERT INTO trade_proposals (id, organization_id, user_id, symbol, timeframe, "
            "direction, entry_price, position_size, leverage, stop_loss, take_profits, "
            "runner_enabled, invalidation, confidence, risk_level, rationale, status, "
            "plan_root_kind) VALUES (%s, %s, %s, 'BTCUSDT', '1h', 'long', 100.5, 0.01, 1, "
            "95.25, '[105]', false, 'below 95', 0.6, 'low', 'test', 'approved', "
            "'manual_demo_test')",
            (PROPOSAL, ORG, USER),
        )
        conn.execute(
            "INSERT INTO trade_plan_revisions (id, plan_id, organization_id, user_id, "
            "account_id, schema_version, operation, expected_account_mode, "
            "permission_attestation_id, permission_attestation_version, execution_venue, "
            "execution_instrument, execution_policy_version, valid_from, valid_until, "
            "semantic_payload, correlation_id, content_hash, presentation_metadata, "
            "plan_authority) VALUES (%s, %s, %s, %s, %s, 'ManualDemoTradePlanV1', "
            "'SUBMIT_ENTRY', 'NET', %s, 'v1', 'BLOFIN_DEMO', 'BTC-USDT', "
            "'manual-blofin-demo/v1', now(), now() + interval '1 day', "
            "'{\"note\": \"café \\\\ tab\\t\"}', %s, repeat('a', 64), '{}', "
            "'manual_demo_test')",
            (REVISION, PROPOSAL, ORG, USER, ACCOUNT, uuid.uuid4(), uuid.uuid4()),
        )
        conn.execute(
            "UPDATE trade_proposals SET latest_plan_revision_id = %s WHERE id = %s",
            (REVISION, PROPOSAL),
        )
        for index in range(AUDIT_ROWS):
            conn.execute(
                "INSERT INTO audit_logs (id, actor, action, resource_type, event_at, "
                "organization_id, redacted_metadata) VALUES (%s, 'system', 'LOGIN', "
                "'user', now() - %s * interval '1 hour', %s, %s)",
                (uuid.uuid4(), index, ORG, '{"n": ' + str(index) + "}"),
            )


@pytest.fixture(scope="module")
def server() -> Any:
    return _server()


@pytest.fixture(scope="module")
def names() -> dict[str, str]:
    return {kind: f"alphatrade_move_{kind}_{WORKER}" for kind in ("src", "dst", "rst", "rtsrc")}


@pytest.fixture(scope="module")
def roles(server: Any) -> Iterator[tuple[str, str]]:
    """Two login-less roles standing in for Supabase's Data API roles."""
    with psycopg.connect(_url(server, "postgres"), autocommit=True) as admin:
        for role in ROLES:
            if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                admin.execute(f'CREATE ROLE "{role}" NOLOGIN')
    yield ROLES
    with psycopg.connect(_url(server, "postgres"), autocommit=True) as admin:
        for role in ROLES:
            admin.execute(f'DROP ROLE IF EXISTS "{role}"')


@pytest.fixture(scope="module")
def source(server: Any, names: dict[str, str], roles: tuple[str, str]) -> Iterator[str]:
    url = _recreate(server, names["src"])
    with psycopg.connect(url, autocommit=True) as conn:
        assert db_move.list_tables(conn) == []
    db_move.upgrade_schema(url, ["head"])
    _seed(url)
    yield url
    _drop(server, names["src"])


def _grant_like_supabase(url: str) -> None:
    """Supabase grants the API roles everything new in public by default."""
    with psycopg.connect(url, autocommit=True) as conn:
        for role in ROLES:
            for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
                conn.execute(
                    f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON {kind} TO "{role}"'
                )


@pytest.fixture
def target(server: Any, names: dict[str, str], roles: tuple[str, str]) -> Iterator[str]:
    url = _recreate(server, names["dst"])
    _grant_like_supabase(url)
    yield url
    _drop(server, names["dst"])


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="local", execution_mode="paper", enable_real_trading=False)


def _rows(url: str, query: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as conn:
        return list(conn.execute(query).fetchall())


def _move(source: str, target: str, settings: Settings, **kwargs: Any) -> db_move.MoveReport:
    return db_move.run_move(
        source, target, settings, dry_run=False, roles=ROLES, log=lambda _: None, **kwargs
    )


def _marker(url: str) -> tuple[str, str, str] | None:
    with psycopg.connect(url) as conn:
        return db_move.read_marker(conn)


def _interrupt_at_refresh_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the next move fail just before it loads refresh_tokens (the last seeded
    table in dependency order; audit_logs and the plan cycle load before it)."""
    real = db_move.load_group

    def failing(target: Any, group: Any, *args: Any, **kwargs: Any) -> list[str]:
        if "refresh_tokens" in group:
            raise RuntimeError("simulated network drop")
        return real(target, group, *args, **kwargs)

    monkeypatch.setattr(db_move, "load_group", failing)


AUDIT_MIDDLE = 'SELECT id FROM audit_logs ORDER BY id::text COLLATE "C" OFFSET 12 LIMIT 1'


# --- Pure functions -------------------------------------------------------------------


def test_copy_groups_put_parents_first_and_merge_cycles() -> None:
    fks = [
        db_move.ForeignKey("a", "child", "parent", False),
        db_move.ForeignKey("b", "parent", "root", False),
        db_move.ForeignKey("c", "x", "y", False),
        db_move.ForeignKey("d", "y", "x", False),
        db_move.ForeignKey("e", "x", "parent", False),
        db_move.ForeignKey("self", "root", "root", False),
    ]
    groups = db_move.copy_groups(["child", "parent", "root", "x", "y", "lonely"], fks)
    position = {table: i for i, group in enumerate(groups) for table in group}
    assert ("x", "y") in groups
    assert position["root"] < position["parent"] < position["child"]
    assert position["parent"] < position["x"]
    assert sorted(t for g in groups for t in g) == ["child", "lonely", "parent", "root", "x", "y"]
    catalog = db_move.Catalog(
        tables=tuple(position), columns={}, types={}, primary_keys={}, foreign_keys=tuple(fks)
    )
    assert catalog.with_dependents({"parent"}) == {"parent", "child", "x", "y"}


def test_host_label_never_shows_credentials_or_full_host() -> None:
    raw = "postgresql://postgres.abc:s3cret@aws-0-eu-central-1.pooler.supabase.com:5432/postgres"
    assert db_move.host_label(raw) == "*.supabase.com"
    assert db_move.host_label("postgres://u:p@127.0.0.1/db") == "127.0.0.1"
    assert db_move.host_label("not a url") == "unknown"
    assert db_move.libpq_url("postgres://u:p@h/db").startswith("postgresql://")


def test_refuses_production_and_real_trading(settings: Settings) -> None:
    assert db_move.settings_refusals(settings) == []
    production = settings.model_copy(update={"environment": Environment.PRODUCTION})
    assert db_move.settings_refusals(production)
    live = settings.model_copy(update={"enable_real_trading": True})
    assert "real trading is enabled" in db_move.settings_refusals(live)
    with pytest.raises(db_move.MoveRefusedError):
        db_move.run_move("postgresql://h/a", "postgresql://h/b", production, dry_run=True)


def test_schema_check_compares_types() -> None:
    def catalog(kind: str) -> db_move.Catalog:
        return db_move.Catalog(
            tables=("t",),
            columns={"t": ("id", "v")},
            types={"t": {"id": "uuid", "v": kind}},
            primary_keys={"t": ("id",)},
        )

    assert db_move.schema_problems(catalog("text"), catalog("text")) == []
    assert db_move.schema_problems(catalog("text"), catalog("integer")) == ["type differs on t.v"]


def test_main_prints_no_connection_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from sqlalchemy.exc import OperationalError

    secret = "postgres.abcdef:pw@aws-0-eu-central-1.pooler.supabase.com"
    monkeypatch.setenv("SOURCE_DATABASE_URL", f"postgresql://{secret}:5432/postgres")
    monkeypatch.setenv("TARGET_DATABASE_URL", "postgresql://u:p@127.0.0.1/other")

    def boom(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("SELECT 1", {}, Exception(f"could not connect to {secret}"))

    monkeypatch.setattr(db_move, "run_move", boom)
    assert db_move.main([]) == 1
    out = capsys.readouterr().out
    assert "OperationalError" in out
    assert "supabase" not in out and "abcdef" not in out


# --- Move -----------------------------------------------------------------------------


def test_dry_run_reports_order_privileges_and_writes_nothing(
    source: str, target: str, settings: Settings
) -> None:
    lines: list[str] = []
    report = db_move.run_move(source, target, settings, dry_run=True, roles=ROLES, log=lines.append)
    assert report.copied == {}
    text = "\n".join(lines)
    assert "group=trade_plan_revisions+trade_proposals" in text
    assert "target_copy_probe=ok" in text
    assert "target_startup_options=honoured" in text
    assert f"target_data_api_roles={ROLES[0]},{ROLES[1]}" in text
    assert re.search(rf"{ROLES[0]}_public_privileges=[1-9]", text)  # Supabase-like defaults
    assert "target_marker=none" in text
    assert "alphatrade:alphatrade" not in text and "127.0.0.1:5432" not in text
    order = [line.split()[1].split("=")[1] for line in lines if line.startswith("order=")]
    assert order.index("organizations") < order.index("execution_accounts")
    assert order.index("users") < order.index("refresh_tokens")
    with psycopg.connect(target) as conn:
        assert db_move.list_tables(conn) == []
        assert db_move.read_marker(conn) is None


def test_move_copies_everything_verifies_and_locks_out_the_data_api(
    source: str, target: str, settings: Settings
) -> None:
    report = _move(source, target, settings)
    assert report.ok, (report.problems, [c for c in report.checks if not c.ok])
    assert set(report.copied.values()) == {"copied"}
    assert all(check.hash_match for check in report.checks)
    query_tokens = "SELECT id, replaced_by_id, token_hash FROM refresh_tokens ORDER BY id"
    assert _rows(target, query_tokens) == _rows(source, query_tokens)
    query_plan = "SELECT semantic_payload::text, content_hash FROM trade_plan_revisions"
    assert _rows(target, query_plan) == _rows(source, query_plan)
    assert _rows(target, "SELECT latest_plan_revision_id FROM trade_proposals") == [(REVISION,)]
    # bot_risk_settings rows seeded by a migration were replaced by the source's rows.
    query_bots = "SELECT * FROM bot_risk_settings ORDER BY 1"
    assert _rows(target, query_bots) == _rows(source, query_bots)
    # Constraints and triggers are back to normal after the load.
    assert _rows(target, "SELECT count(*) FROM pg_constraint WHERE condeferrable") == [(0,)]
    assert _rows(target, "SELECT count(*) FROM pg_trigger WHERE tgenabled <> 'O'") == [(0,)]
    with psycopg.connect(target, autocommit=True) as conn, pytest.raises(psycopg.Error):
        conn.execute("DELETE FROM trade_plan_revisions")  # append-only trigger is active
    assert _rows(target, "SELECT version_num FROM alembic_version") == _rows(
        source, "SELECT version_num FROM alembic_version"
    )
    with psycopg.connect(target) as conn:
        assert db_move.public_api_privileges(conn, ROLES) == {ROLES[0]: 0, ROLES[1]: 0}
    assert _marker(target) == ("move", "complete", report.revision[0])


def test_complete_target_refuses_rerun_and_resume_and_keeps_new_rows(
    source: str, target: str, settings: Settings
) -> None:
    assert _move(source, target, settings).ok
    with psycopg.connect(target, autocommit=True) as conn:
        for _ in range(3):  # the app has started writing to the new database
            conn.execute(
                "INSERT INTO audit_logs (id, actor, action, resource_type, event_at) "
                "VALUES (%s, 'app', 'LOGIN', 'user', now())",
                (uuid.uuid4(),),
            )
    with pytest.raises(db_move.MoveRefusedError, match="not empty"):
        _move(source, target, settings)
    with pytest.raises(db_move.MoveRefusedError, match="found complete"):
        _move(source, target, settings, resume=True)
    assert _rows(target, "SELECT count(*) FROM audit_logs") == [(AUDIT_ROWS + 3,)]


def test_interrupted_move_resumes_and_finishes(
    source: str, target: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _interrupt_at_refresh_tokens(monkeypatch)
    with pytest.raises(RuntimeError, match="network"):
        _move(source, target, settings)
    assert _marker(target)[1] == "in_progress"  # type: ignore[index]
    assert _rows(target, "SELECT count(*) FROM refresh_tokens") == [(0,)]
    monkeypatch.undo()
    with pytest.raises(db_move.MoveRefusedError, match="not empty"):
        _move(source, target, settings)  # without --resume
    report = _move(source, target, settings, resume=True)
    assert report.ok, (report.problems, [c for c in report.checks if not c.ok])
    assert report.copied["refresh_tokens"] == "copied"
    assert report.copied["users"] == report.copied["audit_logs"] == "unchanged"
    query = "SELECT id, replaced_by_id, token_hash FROM refresh_tokens ORDER BY id"
    assert _rows(target, query) == _rows(source, query)
    assert _marker(target)[1] == "complete"  # type: ignore[index]


def test_resume_recopies_a_table_whose_source_changed(
    source: str, target: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _interrupt_at_refresh_tokens(monkeypatch)
    with pytest.raises(RuntimeError):
        _move(source, target, settings)
    monkeypatch.undo()
    assert _rows(target, "SELECT count(*) FROM audit_logs") == [(AUDIT_ROWS,)]
    # Same row count, one middle row changed: only a full hash notices.
    marker = uuid.uuid4().hex
    with psycopg.connect(source, autocommit=True) as conn:
        conn.execute(f"UPDATE audit_logs SET actor = %s WHERE id = ({AUDIT_MIDDLE})", (marker,))
    report = _move(source, target, settings, resume=True)
    assert report.ok
    assert report.copied["audit_logs"] == "copied"
    assert report.copied["users"] == "unchanged"
    assert _rows(target, f"SELECT actor FROM audit_logs WHERE id = ({AUDIT_MIDDLE})") == [(marker,)]


def test_resume_refuses_a_target_with_more_rows_and_deletes_nothing(
    source: str, target: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _interrupt_at_refresh_tokens(monkeypatch)
    with pytest.raises(RuntimeError):
        _move(source, target, settings)
    monkeypatch.undo()
    with psycopg.connect(target, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO audit_logs (id, actor, action, resource_type, event_at) "
            "VALUES (%s, 'app', 'LOGIN', 'user', now())",
            (uuid.uuid4(),),
        )
    with pytest.raises(db_move.MoveRefusedError, match="more rows"):
        _move(source, target, settings, resume=True)
    assert _rows(target, "SELECT count(*) FROM audit_logs") == [(AUDIT_ROWS + 1,)]


def test_verification_catches_a_changed_row(source: str, target: str, settings: Settings) -> None:
    assert _move(source, target, settings).ok
    with psycopg.connect(target, autocommit=True) as conn:
        conn.execute(f"UPDATE audit_logs SET actor = 'tampered' WHERE id = ({AUDIT_MIDDLE})")
    with db_move.connect(source, autocommit=False) as src, db_move.connect(target) as dst:
        data = db_move.connection_source(src)
        catalog = replace(db_move.read_catalog(dst), columns=data.catalog.columns)
        failed = [check for check in db_move.verify(dst, catalog, data) if not check.ok]
    assert [(c.table, c.source_rows == c.target_rows) for c in failed] == [("audit_logs", True)]


@pytest.mark.parametrize(
    ("table", "constraint"),
    [
        ("trade_plan_revisions", "fk_trade_plan_revision_plan_tenant"),
    ],
)
def test_failed_load_leaves_triggers_enabled_then_resumes(
    source: str,
    target: str,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    table: str,
    constraint: str,
) -> None:
    """Control: without deferral of that table's foreign keys, the seeded self
    reference / cycle fails to load. The failed group rolls back with its triggers
    and constraints as they were, and --resume then finishes."""
    real = db_move.read_catalog

    def no_deferral(conn: psycopg.Connection[Any]) -> db_move.Catalog:
        catalog = real(conn)
        keys = tuple(
            replace(fk, deferrable=True) if fk.table == table else fk for fk in catalog.foreign_keys
        )
        return replace(catalog, foreign_keys=keys)

    monkeypatch.setattr(db_move, "read_catalog", no_deferral)
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
        _move(source, target, settings)
    assert excinfo.value.diag.constraint_name == constraint
    monkeypatch.undo()
    assert _rows(target, "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal") != [(0,)]
    assert _rows(target, "SELECT count(*) FROM pg_trigger WHERE tgenabled <> 'O'") == [(0,)]
    assert _rows(target, "SELECT count(*) FROM pg_constraint WHERE condeferrable") == [(0,)]
    assert _marker(target)[1] == "in_progress"  # type: ignore[index]
    assert _move(source, target, settings, resume=True).ok


def test_refuses_same_database(source: str, settings: Settings) -> None:
    with pytest.raises(db_move.MoveRefusedError, match="same database"):
        db_move.run_move(source, source, settings, dry_run=True, log=lambda _: None)


def test_reset_sequences_uses_source_value_and_column_max(target: str) -> None:
    with psycopg.connect(target, autocommit=True) as conn:
        conn.execute("CREATE TABLE seq_probe (id serial PRIMARY KEY)")
        conn.execute("INSERT INTO seq_probe (id) VALUES (40), (41)")
        applied = db_move.reset_sequences(conn, {"seq_probe_id_seq": 7})
        assert applied == {"seq_probe_id_seq": 41}
        applied = db_move.reset_sequences(conn, {"seq_probe_id_seq": 90})
        assert applied == {"seq_probe_id_seq": 90}
        row = conn.execute("INSERT INTO seq_probe DEFAULT VALUES RETURNING id").fetchone()
        assert row == (91,)


_ROUND_TRIP_TABLE = (
    "CREATE TABLE rt (id integer PRIMARY KEY, t text, b bytea, arr text[], iarr integer[], "
    "n numeric(40, 12), f double precision, r real, ts timestamptz, tsn timestamp, d date, "
    "j jsonb, js json, iv interval, u uuid, bo boolean)"
)
_ROUND_TRIP_ROWS = (
    "INSERT INTO rt VALUES "
    "(1, '', '\\x'::bytea, '{}', '{}', 0, 0, 0, '2026-12-03 10:00:00.123456+00', "
    "'2026-12-03 10:00:00.5', '2026-12-03', '{}', '{}', '0', gen_random_uuid(), false), "
    "(2, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, "
    "NULL), "
    "(3, E'tab\\tnew\\nline back\\\\slash \"q\" café é\U0001f600 \\\\N', "
    "'\\x00ff5c0a0d'::bytea, ARRAY['a,b', NULL, '', 'quote\"', 'back\\\\', 'NULL'], "
    "ARRAY[1, NULL, -3], 12345678901234567890.123456789012, 'NaN', '-Infinity', "
    "'infinity', '-infinity', '0001-01-01', '{\"k\": [1, 2.50, null, \"\\\\u00e9\"]}', "
    "'{ \"spaced\" :  1 }', '1 year 2 mons -3 days 04:05:06.7', gen_random_uuid(), true), "
    "(4, 'NULL', '\\x5c4e'::bytea, ARRAY['\\\\N'], ARRAY[2147483647], -0.000000000001, "
    "1e-300, 3.4e38, '1970-01-01 00:00:00+00', '2026-02-28 23:59:59.999999', "
    "'9999-12-31', 'null', '\"s\"', '-1 microseconds', gen_random_uuid(), NULL), "
    "(5, NULL, NULL, NULL, NULL, '-0', '-0', 1.5, NULL, NULL, NULL, NULL, NULL, NULL, NULL, "
    "NULL)"
)


def test_round_trip_keeps_nulls_empty_strings_bytes_arrays_and_numbers(
    server: Any, names: dict[str, str], target: str
) -> None:
    source = _recreate(server, names["rtsrc"])
    try:
        for url in (source, target):
            with psycopg.connect(url, autocommit=True) as conn:
                conn.execute(_ROUND_TRIP_TABLE)
        with psycopg.connect(source, autocommit=True) as conn:
            conn.execute(_ROUND_TRIP_ROWS)
        with db_move.connect(source, autocommit=False) as src, db_move.connect(target) as dst:
            data = db_move.connection_source(src)
            catalog = replace(db_move.read_catalog(dst), columns=data.catalog.columns)
            assert db_move.load_group(dst, ("rt",), catalog, data.stream, tables={"rt"}) == ["rt"]
            assert all(check.ok for check in db_move.verify(dst, catalog, data))
        # Python values where they compare cleanly (NaN != NaN; infinite timestamps
        # do not load), then the exact text of every row.
        query = "SELECT id, t, b, arr, iarr, n, j, js, iv, u, bo FROM rt ORDER BY id"
        assert _rows(target, query) == _rows(source, query)
        assert _rows(target, "SELECT t IS NULL, t = '' FROM rt WHERE id IN (1, 2) ORDER BY id") == [
            (False, True),
            (True, None),
        ]
        text_query = "SELECT rt::text FROM rt ORDER BY id"  # float/NaN/-0/infinity exactly
        assert _rows(target, text_query) == _rows(source, text_query)
    finally:
        _drop(server, names["rtsrc"])


# --- Backup ---------------------------------------------------------------------------


class FakeS3:
    """In-memory S3 that checks every request carries a SigV4 header for our key."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        assert auth.startswith("AWS4-HMAC-SHA256 Credential=test-key/")
        assert "secret" not in auth
        path = request.url.path
        assert path.startswith("/bucket")
        key = path[len("/bucket/") :]
        if request.method == "PUT":
            body = request.read()
            assert len(body) == int(request.headers["content-length"])
            assert hashlib.sha256(body).hexdigest() == request.headers["x-amz-content-sha256"]
            self.objects[key] = body
            return httpx.Response(200)
        if request.method == "DELETE":
            self.objects.pop(key, None)
            return httpx.Response(204)
        if request.method == "GET" and key:
            if key not in self.objects:
                return httpx.Response(404, content=b"<Error><Code>NoSuchKey</Code></Error>")
            return httpx.Response(200, content=self.objects[key])
        prefix = request.url.params.get("prefix", "")
        items = "".join(
            f"<Contents><Key>{k}</Key><Size>{len(v)}</Size></Contents>"
            for k, v in sorted(self.objects.items())
            if k.startswith(prefix)
        )
        return httpx.Response(
            200,
            content=(
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"{items}</ListBucketResult>"
            ).encode(),
        )


S3_ENV = {
    "BACKUP_S3_ENDPOINT": "https://r2.example.test",
    "BACKUP_S3_BUCKET": "bucket",
    "BACKUP_S3_ACCESS_KEY_ID": "test-key",
    "BACKUP_S3_SECRET_ACCESS_KEY": "secret",
}


@pytest.fixture
def fake_s3() -> tuple[FakeS3, S3Client]:
    fake = FakeS3()
    config = S3Config.from_env(S3_ENV)
    assert "secret" not in repr(config)
    return fake, S3Client(config, httpx.Client(transport=httpx.MockTransport(fake.handler)))


def test_s3_config_names_missing_settings_only() -> None:
    with pytest.raises(S3Error, match="BACKUP_S3_BUCKET") as excinfo:
        S3Config.from_env({"BACKUP_S3_ENDPOINT": "https://x", "BACKUP_S3_ACCESS_KEY_ID": "k"})
    assert "https://x" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("endpoint", "allowed"),
    [
        ("https://acct.r2.cloudflarestorage.com", True),
        ("http://127.0.0.1:9000", True),
        ("http://localhost:9000", True),
        ("http://127.0.0.1.evil.example", False),
        ("http://localhost.evil.example", False),
        ("http://r2.example.test", False),
        ("https://user:pw@r2.example.test", False),
        ("https://r2.example.test/bucket", False),
        ("ftp://127.0.0.1", False),
        ("https://", False),
    ],
)
def test_endpoint_check(endpoint: str, allowed: bool) -> None:
    assert endpoint_allowed(endpoint) is allowed


def test_prune_and_latest_stay_inside_one_environment(fake_s3: tuple[FakeS3, S3Client]) -> None:
    fake, client = fake_s3
    keys = {
        "staging-old": "alphatrade-db/alphatrade-staging-20261201T000000Z.tar",
        "staging-new": "alphatrade-db/alphatrade-staging-20261203T000000Z.tar",
        "local-old": "alphatrade-db/alphatrade-local-20261101T000000Z.tar",
        "local-new": "alphatrade-db/alphatrade-local-20261202T000000Z.tar",
    }
    for key in keys.values():
        fake.objects[key] = b"x"
    fake.objects["alphatrade-db/notes.txt"] = b"keep me"
    # "staging" sorts after "local" as text; latest must still be per environment.
    assert db_backup.backup_keys(client, "local") == [keys["local-old"], keys["local-new"]]
    assert db_backup.backup_keys(client, "staging")[-1] == keys["staging-new"]
    # A clock-skewed upload that sorts oldest is still never deleted by its own run.
    skewed = "alphatrade-db/alphatrade-local-20200101T000000Z.tar"
    fake.objects[skewed] = b"just uploaded"
    deleted = db_backup.prune(client, 1, "local", protect=skewed, log=lambda _: None)
    assert deleted == [keys["local-old"]]
    assert skewed in fake.objects and keys["local-new"] in fake.objects
    assert keys["staging-old"] in fake.objects and "alphatrade-db/notes.txt" in fake.objects


def test_backup_uploads_prunes_and_restores(
    server: Any,
    names: dict[str, str],
    source: str,
    settings: Settings,
    fake_s3: tuple[FakeS3, S3Client],
    tmp_path: Path,
) -> None:
    fake, client = fake_s3
    stale = "alphatrade-db/alphatrade-local-20260101T000000Z.tar"
    other_env = "alphatrade-db/alphatrade-staging-20990101T000000Z.tar"
    fake.objects[stale] = b"old"
    fake.objects[other_env] = b"staging"
    fake.objects["alphatrade-db/notes.txt"] = b"keep me"

    key = db_backup.run_backup(source, client, settings, keep=1, workdir=tmp_path, log=print)
    assert sorted(fake.objects) == sorted([key, other_env, "alphatrade-db/notes.txt"])
    with tarfile.open(fileobj=io.BytesIO(fake.objects[key])) as archive:
        manifest = db_backup.read_manifest(archive)
    assert manifest["tables"]["refresh_tokens"]["rows"] == 2
    assert manifest["revision"]

    restore_url = _recreate(server, names["rst"])
    try:
        _grant_like_supabase(restore_url)
        # --resume on a database this tool never touched is refused.
        with pytest.raises(db_move.MoveRefusedError, match="no marker"):
            _restore(client, settings, tmp_path, restore_url, resume=True)
        report = _restore(client, settings, tmp_path, restore_url)
        assert report.ok, (report.problems, [c for c in report.checks if not c.ok])
        query = "SELECT id, replaced_by_id, token_hash FROM refresh_tokens ORDER BY id"
        assert _rows(restore_url, query) == _rows(source, query)
        assert _rows(restore_url, "SELECT count(*) FROM audit_logs") == [(AUDIT_ROWS,)]
        with psycopg.connect(restore_url) as conn:
            assert db_move.public_api_privileges(conn, ROLES) == {ROLES[0]: 0, ROLES[1]: 0}
            assert db_move.read_marker(conn)[:2] == ("restore", "complete")  # type: ignore[index]
        with pytest.raises(db_move.MoveRefusedError, match="not empty"):
            _restore(client, settings, tmp_path, restore_url)
        with pytest.raises(db_move.MoveRefusedError, match="found complete"):
            _restore(client, settings, tmp_path, restore_url, resume=True)
    finally:
        _drop(server, names["rst"])


def _restore(
    client: S3Client, settings: Settings, workdir: Path, url: str, *, resume: bool = False
) -> db_move.MoveReport:
    return db_backup.run_restore(
        "latest",
        url,
        client,
        settings,
        resume=resume,
        workdir=workdir,
        roles=ROLES,
        log=lambda _: None,
    )


def test_restore_rejects_a_corrupt_archive(source: str, tmp_path: Path) -> None:
    path = tmp_path / "a.tar"
    db_backup.create_archive(source, path, log=lambda _: None)
    with tarfile.open(path) as archive:
        manifest = db_backup.read_manifest(archive)
    manifest["tables"]["users"]["sha256"] = "0" * 64
    with tarfile.open(path) as archive, pytest.raises(db_backup.BackupError, match="corrupt"):
        db_backup.check_members(archive, manifest)


def test_backup_main_prints_no_endpoint_or_bucket(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in S3_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("BACKUP_S3_BUCKET", "private-bucket-name")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@127.0.0.1/db")

    def boom(*args: Any, **kwargs: Any) -> str:
        raise httpx.ConnectError("https://r2.example.test/private-bucket-name unreachable")

    monkeypatch.setattr(db_backup, "run_backup", boom)
    assert db_backup.main([]) == 1
    out = capsys.readouterr().out
    assert "ConnectError" in out
    assert "r2.example.test" not in out and "private-bucket-name" not in out


def test_open_rows_leave_guest_sandbox_sample_trades_out(source: str) -> None:
    """A guest sandbox's open sample trades are counted apart and do not block a move."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.models import JournalTrade, Organization
    from app.schemas.common import (
        JournalTradeSource,
        JournalTradeStatus,
        TradeDirection,
        TradeResult,
    )

    def open_trade(organization_id: uuid.UUID) -> JournalTrade:
        return JournalTrade(
            id=uuid.uuid4(),
            organization_id=organization_id,
            user_id=USER,
            source=JournalTradeSource.MANUAL,
            status=JournalTradeStatus.OPEN,
            symbol="BTCUSDT",
            timeframe="4h",
            direction=TradeDirection.LONG,
            entry_price=Decimal("90000"),
            entry_time=datetime.now(UTC),
            result=TradeResult.OPEN,
        )

    engine = create_engine(db_move.sqlalchemy_url(source))
    try:
        with Session(engine) as session:
            guest = uuid.uuid4()
            session.add(Organization(id=guest, name="Guest demo", is_guest_sandbox=True))
            session.flush()
            session.add_all([open_trade(guest), open_trade(guest), open_trade(ORG)])
            session.flush()
            conn = session.connection().connection.driver_connection
            assert conn is not None
            assert db_move.open_position_counts(conn)["journal_trades"] == 1
            assert db_move.open_position_counts(conn, guest=True)["journal_trades"] == 2
            session.rollback()
    finally:
        engine.dispose()
    with psycopg.connect(source) as check:
        assert db_move.open_position_counts(check) == {"positions": 0, "journal_trades": 0}
