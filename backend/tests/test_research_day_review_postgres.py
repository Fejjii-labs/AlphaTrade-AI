"""Research -> Day review on PostgreSQL: two concurrent first verdicts on the same new setup.

Before the upsert, both requests found no row and inserted one; the second failed on the
unique constraint (organization, setup) with a 500. Now the second waits for the first, then
updates its row: both succeed and the later verdict wins.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes import research_day_review as routes
from app.db.models import Organization, User
from app.db.research_day_review import ResearchSetupFeedbackRow

ORG = uuid.UUID("5b9e0f1a-2c3d-4e5f-8a6b-7c8d9e0f1a2b")
USER = uuid.UUID("6c0f1a2b-3d4e-4f60-9b7c-8d9e0f1a2b3c")
KEY = "c" * 32
DAY = date(2026, 12, 3)


@pytest.fixture
def factory() -> Iterator[sessionmaker[Session]]:
    from tests.support.postgres_template import clone_database, drop_clone, fixture_postgres_url

    # No localhost default: unset skips locally and fails under CI=true.
    url = fixture_postgres_url()
    if not url:
        pytest.skip("Set PHASE1_POSTGRES_URL or AT028_POSTGRES_URL to a disposable PostgreSQL")
    try:
        engine = clone_database(url)
    except OperationalError:
        pytest.skip("PostgreSQL is unavailable for the Day review feedback race test.")
    try:
        made = sessionmaker(bind=engine, expire_on_commit=False)
        with made() as session:
            session.add(Organization(id=ORG, name="Day review races"))
            session.add(User(id=USER, email="day-review-race@test.example", hashed_password="x"))
            session.commit()
        yield made
    finally:
        drop_clone(engine)


def _values(verdict: str, note: str | None) -> dict[str, object]:
    now = datetime.now(UTC)
    return {
        "organization_id": ORG,
        "user_id": USER,
        "day": DAY,
        "setup_key": KEY,
        "verdict": verdict,
        "note": note,
        "created_at": now,
        "updated_at": now,
    }


def test_two_concurrent_first_verdicts_both_succeed_and_the_later_wins(
    factory: sessionmaker[Session],
) -> None:
    outcome: dict[str, BaseException | None] = {"error": None}
    started = threading.Event()

    def b() -> None:
        with factory() as session:
            started.set()
            try:
                routes._upsert_feedback(session, _values("bot_wrong", "second tab"))
                session.commit()
            except BaseException as exc:  # recorded for the assertion
                outcome["error"] = exc

    with factory() as session_a:
        routes._upsert_feedback(session_a, _values("good_call", None))  # inserted, not committed
        thread = threading.Thread(target=b)
        thread.start()
        assert started.wait(5)
        thread.join(0.5)
        assert thread.is_alive(), "B must wait for A's uncommitted row"
        session_a.commit()
    thread.join(10)
    assert not thread.is_alive()
    assert outcome["error"] is None
    with factory() as session:
        rows = list(session.scalars(select(ResearchSetupFeedbackRow)))
        assert len(rows) == 1
        assert (rows[0].verdict, rows[0].note) == ("bot_wrong", "second tab")
