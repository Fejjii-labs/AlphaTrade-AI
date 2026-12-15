"""Seed an organization row that also fits a schema migrated only to an older revision.

``Organization`` gained ``is_guest_sandbox`` (with a client-side default) in ``b7guestdemo001``,
so an ORM insert always names that column. Migration tests that upgrade to an older revision,
seed through these shared fixtures and then upgrade to head would fail on the INSERT. This
helper names only the columns every revision has; the rest take their server defaults
(``is_guest_sandbox`` defaults to false, so the row is never a guest sandbox).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.db.models import Organization

_INSERT_ORGANIZATION = text("INSERT INTO organizations (id, name) VALUES (:id, :name)").bindparams(
    bindparam("id", type_=Organization.__table__.c.id.type),
    bindparam("name", type_=Organization.__table__.c.name.type),
)


def insert_organization_row(session: Session, organization_id: UUID, name: str) -> None:
    """Insert a non-guest organization with only the columns present since the first revision."""
    session.execute(_INSERT_ORGANIZATION, {"id": organization_id, "name": name})
