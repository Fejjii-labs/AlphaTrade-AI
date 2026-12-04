"""Research -> Ideas on PostgreSQL: two sessions racing on one idea.

Session A holds the row lock (as a confirm or withdraw in flight would); session B's edit,
confirm or late model draft must wait for it, then re-read the row and refuse or discard.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import ConflictError
from app.db.models import Organization, User
from app.schemas.research_ideas import IdeaCreate, IdeaRule, IdeaUpdate
from app.services import research_ideas as service
from app.services.research_idea_draft import DRAFT_PROMPT, DraftResult

ORG = uuid.UUID("7d0c1a2b-3c4d-4e5f-8a9b-0c1d2e3f4a5b")
USER = uuid.UUID("8e1d2b3c-4d5e-4f60-9b0c-1d2e3f4a5b6c")
RULE: dict[str, Any] = {
    "title": "Break-even at +1R",
    "change": "Move the stop to break-even once price has reached +1R.",
    "applies_to": "Nested trades on BTCUSDT, 30m.",
    "compared_with": "The current live rules on the same trades.",
    "lab_fit": "expressible",
    "lab_note": "stop mode be_at_r with x 1.0",
}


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
        pytest.skip("PostgreSQL is unavailable for the Research ideas race tests.")
    try:
        made = sessionmaker(bind=engine, expire_on_commit=False)
        with made() as session:
            session.add(Organization(id=ORG, name="Research ideas races"))
            session.add(User(id=USER, email="ideas-race@test.example", hashed_password="x"))
            session.commit()
        yield made
    finally:
        drop_clone(engine)


def _draft_with_rule(factory: sessionmaker[Session]) -> uuid.UUID:
    """A draft idea whose model draft has landed (rule written, nothing in flight)."""
    with factory() as session:
        row, job = service.create_idea(
            session, organization_id=ORG, user_id=USER, body=IdeaCreate(text="Break-even at +1R.")
        )
        assert job is not None
        service.apply_draft_result(session, job, _result())
        return row.id


def _result(title: str = RULE["title"]) -> DraftResult:
    return DraftResult(
        rule=IdeaRule.model_validate({**RULE, "title": title}),
        model="tier-a",
        prompt_id=DRAFT_PROMPT.id,
        prompt_version=DRAFT_PROMPT.version,
    )


def _race(
    factory: sessionmaker[Session],
    idea_id: uuid.UUID,
    first: Callable[[Session], object],
    second: Callable[[Session], object],
) -> BaseException | None:
    """A locks the row and runs ``first``; B runs ``second`` meanwhile and must wait for A.

    Returns what B raised (or None).
    """
    outcome: dict[str, BaseException | None] = {"error": None}
    started = threading.Event()

    def b() -> None:
        with factory() as session:
            started.set()
            try:
                second(session)
            except BaseException as exc:  # recorded for the assertion
                outcome["error"] = exc

    with factory() as session_a:
        service._locked(session_a, ORG, idea_id)  # A holds the lock from here
        thread = threading.Thread(target=b)
        thread.start()
        assert started.wait(5)
        thread.join(0.5)
        assert thread.is_alive(), "B must wait for A's row lock"
        first(session_a)  # commits, releasing the lock
    thread.join(10)
    assert not thread.is_alive()
    return outcome["error"]


def test_an_edit_racing_a_confirm_is_refused_and_the_hash_stays_true(
    factory: sessionmaker[Session],
) -> None:
    idea_id = _draft_with_rule(factory)
    error = _race(
        factory,
        idea_id,
        lambda s: service.confirm_idea(s, ORG, idea_id),
        lambda s: service.update_idea(
            s, ORG, idea_id, IdeaUpdate(rule=IdeaRule(**{**RULE, "change": "Break-even at 2R."}))
        ),
    )
    assert isinstance(error, ConflictError)
    with factory() as session:
        row = service.get_idea(session, ORG, idea_id)
        assert row.status == "confirmed" and row.rule == RULE
        assert service.payload_sha256(service.confirmed_payload(row)) == row.confirmed_sha256
        assert len(service.export_for_tonight(session, ORG, {})["ideas"]) == 1


def test_a_confirm_racing_a_withdraw_is_refused_and_nothing_is_exported(
    factory: sessionmaker[Session],
) -> None:
    idea_id = _draft_with_rule(factory)
    error = _race(
        factory,
        idea_id,
        lambda s: service.withdraw_idea(s, ORG, idea_id),
        lambda s: service.confirm_idea(s, ORG, idea_id),
    )
    assert isinstance(error, ConflictError)
    with factory() as session:
        row = service.get_idea(session, ORG, idea_id)
        assert row.status == "withdrawn" and row.confirmed_at is None
        assert service.export_for_tonight(session, ORG, {})["ideas"] == []


def test_a_late_draft_racing_a_confirm_is_discarded(factory: sessionmaker[Session]) -> None:
    idea_id = _draft_with_rule(factory)
    with factory() as session:
        _, job = service.request_redraft(session, ORG, USER, idea_id)
        assert job is not None
        # The owner gave up waiting: the draft went stale, so confirming is allowed again.
        row = service.get_idea(session, ORG, idea_id)
        row.draft_started_at = datetime.now(UTC) - service.DRAFT_STALE_AFTER - timedelta(seconds=1)
        session.commit()
    error = _race(
        factory,
        idea_id,
        lambda s: service.confirm_idea(s, ORG, idea_id),
        lambda s: service.apply_draft_result(s, job, _result("A late model draft")),
    )
    assert error is None
    with factory() as session:
        row = service.get_idea(session, ORG, idea_id)
        assert row.status == "confirmed" and row.rule == RULE
        assert row.draft_state == "idle"
        assert service.payload_sha256(service.confirmed_payload(row)) == row.confirmed_sha256
