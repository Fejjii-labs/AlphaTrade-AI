"""Database move and backup kit against two real local PostgreSQL databases.

Creates ``alphatrade_move_src_<worker>`` / ``alphatrade_move_dst_<worker>`` (and a
restore database) on the server named by ``DB_MOVE_TEST_SERVER`` (or the CI
fixture URL's server), never the shared test templates, and drops them after.
"""

from __future__ import annotations

import io
import os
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
from app.operations.s3_client import S3Client, S3Config

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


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
TOKEN_PARENT, TOKEN_CHILD = uuid.uuid4(), uuid.uuid4()
ACCOUNT, PROPOSAL, REVISION = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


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
        # The update writes a new parent tuple after the child: COPY now emits the
        # child first, which only a deferred self-reference accepts.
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
        for index in range(25):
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
    worker = os.environ.get("PYTEST_XDIST_WORKER", "master")
    return {
        "src": f"alphatrade_move_src_{worker}",
        "dst": f"alphatrade_move_dst_{worker}",
        "restore": f"alphatrade_move_rst_{worker}",
    }


@pytest.fixture(scope="module")
def source(server: Any, names: dict[str, str]) -> Iterator[str]:
    url = _recreate(server, names["src"])
    with psycopg.connect(url, autocommit=True) as conn:
        assert db_move.list_tables(conn) == []
    db_move.upgrade_schema(url, ["head"])
    _seed(url)
    yield url
    _drop(server, names["src"])


@pytest.fixture
def target(server: Any, names: dict[str, str]) -> Iterator[str]:
    url = _recreate(server, names["dst"])
    yield url
    _drop(server, names["dst"])


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="local", execution_mode="paper", enable_real_trading=False)


def _rows(url: str, query: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as conn:
        return list(conn.execute(query).fetchall())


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


def test_dry_run_reports_order_and_writes_nothing(
    source: str, target: str, settings: Settings
) -> None:
    lines: list[str] = []
    report = db_move.run_move(source, target, settings, dry_run=True, log=lines.append)
    assert report.copied == {}
    text = "\n".join(lines)
    assert "group=trade_plan_revisions+trade_proposals" in text
    assert "target_copy_probe=ok" in text
    assert "target_startup_options=honoured" in text
    assert "alphatrade:alphatrade" not in text and "127.0.0.1:5432" not in text
    order = [line.split()[1].split("=")[1] for line in lines if line.startswith("order=")]
    assert order.index("organizations") < order.index("execution_accounts")
    assert order.index("users") < order.index("refresh_tokens")
    assert db_move.list_tables(psycopg.connect(target)) == []


def test_move_copies_everything_and_verifies(source: str, target: str, settings: Settings) -> None:
    lines: list[str] = []
    report = db_move.run_move(source, target, settings, dry_run=False, log=lines.append)
    assert report.ok, (report.problems, [c for c in report.checks if not c.ok])
    assert report.copied["refresh_tokens"] == "copied"
    assert any(check.checksum_match for check in report.checks if check.table == "audit_logs")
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

    # Without --resume a non-empty target is refused; with it, nothing is recopied.
    with pytest.raises(db_move.MoveRefusedError, match="not empty"):
        db_move.run_move(source, target, settings, dry_run=False, log=lines.append)
    again = db_move.run_move(source, target, settings, dry_run=False, resume=True, log=print)
    assert again.ok
    assert set(again.copied.values()) == {"skipped"}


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
            import hashlib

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


@pytest.fixture
def fake_s3() -> tuple[FakeS3, S3Client]:
    fake = FakeS3()
    config = S3Config.from_env(
        {
            "BACKUP_S3_ENDPOINT": "https://r2.example.test",
            "BACKUP_S3_BUCKET": "bucket",
            "BACKUP_S3_ACCESS_KEY_ID": "test-key",
            "BACKUP_S3_SECRET_ACCESS_KEY": "secret",
        }
    )
    assert "secret" not in repr(config)
    return fake, S3Client(config, httpx.Client(transport=httpx.MockTransport(fake.handler)))


def test_s3_config_names_missing_settings_only() -> None:
    with pytest.raises(Exception, match="BACKUP_S3_BUCKET") as excinfo:
        S3Config.from_env({"BACKUP_S3_ENDPOINT": "https://x", "BACKUP_S3_ACCESS_KEY_ID": "k"})
    assert "https://x" not in str(excinfo.value)


def test_backup_uploads_prunes_and_restores(
    server: Any,
    names: dict[str, str],
    source: str,
    settings: Settings,
    fake_s3: tuple[FakeS3, S3Client],
    tmp_path: Path,
) -> None:
    fake, client = fake_s3
    # Two stale archives and one unrelated object under the prefix.
    for stamp in ("20260101T000000Z", "20260102T000000Z"):
        fake.objects[f"alphatrade-db/alphatrade-local-{stamp}.tar"] = b"old"
    fake.objects["alphatrade-db/notes.txt"] = b"keep me"

    key = db_backup.run_backup(source, client, settings, keep=2, workdir=tmp_path, log=print)
    assert key in fake.objects
    assert sorted(fake.objects) == [
        "alphatrade-db/alphatrade-local-20260102T000000Z.tar",
        key,
        "alphatrade-db/notes.txt",
    ]
    with tarfile.open(fileobj=io.BytesIO(fake.objects[key])) as archive:
        manifest = db_backup.read_manifest(archive)
    assert manifest["tables"]["refresh_tokens"]["rows"] == 2
    assert manifest["revision"]

    restore_url = _recreate(server, names["restore"])
    try:
        report = db_backup.run_restore(
            "latest", restore_url, client, settings, resume=False, workdir=tmp_path, log=print
        )
        assert report.ok, (report.problems, [c for c in report.checks if not c.ok])
        query = "SELECT id, replaced_by_id, token_hash FROM refresh_tokens ORDER BY id"
        assert _rows(restore_url, query) == _rows(source, query)
        assert _rows(restore_url, "SELECT count(*) FROM audit_logs") == [(25,)]
        # A second restore into the now non-empty database is refused.
        with pytest.raises(db_move.MoveRefusedError, match="not empty"):
            db_backup.run_restore(
                key, restore_url, client, settings, resume=False, workdir=tmp_path, log=print
            )
    finally:
        _drop(server, names["restore"])


def test_restore_rejects_a_corrupt_archive(source: str, settings: Settings, tmp_path: Path) -> None:
    path = tmp_path / "a.tar"
    db_backup.create_archive(source, path, log=lambda _: None)
    with tarfile.open(path) as archive:
        manifest = db_backup.read_manifest(archive)
    manifest["tables"]["users"]["sha256"] = "0" * 64
    with tarfile.open(path) as archive, pytest.raises(db_backup.BackupError, match="corrupt"):
        db_backup.check_members(archive, manifest)


def test_layout_needs_the_deferred_load(
    source: str, target: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: if no foreign key is made deferrable, the seeded layout fails to load."""
    real = db_move.read_catalog

    def no_deferral(conn: psycopg.Connection[Any]) -> db_move.Catalog:
        catalog = real(conn)
        keys = tuple(replace(fk, deferrable=True) for fk in catalog.foreign_keys)
        return replace(catalog, foreign_keys=keys)

    monkeypatch.setattr(db_move, "read_catalog", no_deferral)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        db_move.run_move(source, target, settings, dry_run=False, log=lambda _: None)
