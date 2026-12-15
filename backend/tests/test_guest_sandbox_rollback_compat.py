"""``organization_is_guest`` on the PR237 rollback target, whose ``Organization`` model has no
``is_guest_sandbox`` attribute (the quota-block path calls it). SQLite, no Postgres needed;
the full overlay is covered by ``tests/test_pr237_migration_aware_rollback.py``."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import String, Uuid, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

import app.db.models
from app.core.guest_sandbox import organization_is_guest


class _OldBase(DeclarativeBase):
    pass


class _OldOrganization(_OldBase):
    """The reviewed base's model: no guest flag."""

    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))


@pytest.fixture
def old_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.db.models, "Organization", _OldOrganization)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    with Session(engine) as session:
        yield session
    engine.dispose()


def _insert(session: Session, org: uuid.UUID, *, guest: bool | None) -> None:
    if guest is None:
        session.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, 'o')"), {"id": org.hex}
        )
    else:
        session.execute(
            text("INSERT INTO organizations (id, name, is_guest_sandbox) VALUES (:id, 'o', :g)"),
            {"id": org.hex, "g": guest},
        )


def test_old_model_reads_the_flag_from_the_table_when_the_column_exists(
    old_model: None, session: Session
) -> None:
    session.execute(
        text(
            "CREATE TABLE organizations (id CHAR(32) PRIMARY KEY, name VARCHAR(200), "
            "is_guest_sandbox BOOLEAN NOT NULL DEFAULT 0)"
        )
    )
    guest, member = uuid.uuid4(), uuid.uuid4()
    _insert(session, guest, guest=True)
    _insert(session, member, guest=False)
    assert organization_is_guest(session, guest) is True
    assert organization_is_guest(session, member) is False
    assert organization_is_guest(session, uuid.uuid4()) is False


def test_old_model_and_old_schema_mean_no_guest_can_exist(
    old_model: None, session: Session
) -> None:
    session.execute(text("CREATE TABLE organizations (id CHAR(32) PRIMARY KEY, name VARCHAR(200))"))
    org = uuid.uuid4()
    _insert(session, org, guest=None)
    assert organization_is_guest(session, org) is False
