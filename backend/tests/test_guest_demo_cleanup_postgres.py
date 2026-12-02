"""Guest sandbox cleanup against real PostgreSQL triggers (immutability, FKs).

Runs only with ``GUEST_CLEANUP_POSTGRES_URL`` pointing at a private loopback database
(never ``alphatrade_test``). Everything is rolled back.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.db.models import Organization, User
from app.providers.qdrant import InMemoryVectorStore
from app.services.guest_demo_service import delete_sandboxes
from app.workers.guest_demo_cleanup import purge_guest_vectors

URL = os.environ.get("GUEST_CLEANUP_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="GUEST_CLEANUP_POSTGRES_URL not set")


def test_seeded_sandbox_is_fully_deleted_despite_immutability_triggers() -> None:
    assert URL.endswith("/alphatrade_test_guest") or not URL.endswith("/alphatrade_test")
    assert "localhost" in URL or "127.0.0.1" in URL
    engine = create_engine(URL)
    from app.services.guest_demo_seed import seed_guest_sandbox

    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    settings = Settings(environment="local", provider_mode="mock", market_data_provider="mock")
    with Session(engine) as session:
        session.add(
            Organization(
                id=org_id,
                name=f"Guest demo {org_id.hex[:8]}",
                is_guest_sandbox=True,
                guest_expires_at=datetime.now(UTC),
            )
        )
        session.add(
            User(
                id=user_id,
                email=f"g-{org_id.hex[:8]}@guest-demo.example",
                hashed_password="!x",
                email_verified=True,
            )
        )
        session.flush()
        from app.db.models import Membership
        from app.schemas.common import MembershipRole

        session.add(Membership(user_id=user_id, organization_id=org_id, role=MembershipRole.OWNER))
        session.flush()
        seed_guest_sandbox(
            session, settings, organization_id=org_id, user_id=user_id, now=datetime.now(UTC)
        )
        store = InMemoryVectorStore()
        report = delete_sandboxes(
            session, [org_id], vector_purger=lambda s, ids: purge_guest_vectors(s, ids, store=store)
        )
        assert report.organizations_deleted == 1 and report.rows_deleted > 100
        leftovers = 0
        for table in Base.metadata.sorted_tables:
            if "organization_id" in table.c:
                leftovers += int(
                    session.scalar(
                        select(func.count())
                        .select_from(table)
                        .where(table.c.organization_id == org_id)
                    )
                    or 0
                )
        assert leftovers == 0
        assert session.get(User, user_id) is None
        session.rollback()
