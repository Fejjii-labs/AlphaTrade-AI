"""Research -> Ideas on PostgreSQL: two sessions racing on one idea.

Session A holds the row lock (as a confirm or withdraw in flight would); session B's edit,
confirm or late model draft must wait for it, then re-read the row and refuse or discard. Also:
a confirm carrying a stale revision, the per-organization lock on the daily draft cap, and at
most one open "Ask to apply to the bot" request per idea.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import ConflictError
from app.db.models import Organization, User
from app.db.research_ideas import ResearchIdeaApplyRequestRow, ResearchIdeaDraftRequestRow
from app.schemas.research_ideas import ApplyRequestCreate, IdeaCreate, IdeaRule, IdeaUpdate
from app.services import research_apply_requests as apply_service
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


def _rev(factory: sessionmaker[Session], idea_id: uuid.UUID) -> int:
    """The revision the owner saw before the race."""
    with factory() as session:
        return service.get_idea(session, ORG, idea_id).revision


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
        lambda s: service.confirm_idea(s, ORG, idea_id, revision=_rev(factory, idea_id)),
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
        lambda s: service.confirm_idea(s, ORG, idea_id, revision=_rev(factory, idea_id)),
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
        lambda s: service.confirm_idea(s, ORG, idea_id, revision=_rev(factory, idea_id)),
        lambda s: service.apply_draft_result(s, job, _result("A late model draft")),
    )
    assert error is None
    with factory() as session:
        row = service.get_idea(session, ORG, idea_id)
        assert row.status == "confirmed" and row.rule == RULE
        assert row.draft_state == "idle"
        assert service.payload_sha256(service.confirmed_payload(row)) == row.confirmed_sha256


# --------------------------------------------------------------------------- #
# Polish (4 Dec): stale confirm, the daily draft cap lock, one open apply request
# --------------------------------------------------------------------------- #


def test_a_confirm_with_the_revision_seen_before_an_edit_landed_is_refused(
    factory: sessionmaker[Session],
) -> None:
    idea_id = _draft_with_rule(factory)
    seen = _rev(factory, idea_id)  # what the owner's tab shows
    changed = IdeaRule(**{**RULE, "change": "Move the stop to break-even at +1.5R."})
    error = _race(
        factory,
        idea_id,
        lambda s: service.update_idea(s, ORG, idea_id, IdeaUpdate(rule=changed)),
        lambda s: service.confirm_idea(s, ORG, idea_id, revision=seen),
    )
    assert isinstance(error, ConflictError) and "changed since you opened it" in str(error)
    with factory() as session:
        row = service.get_idea(session, ORG, idea_id)
        assert row.status == "draft" and row.confirmed_at is None
        assert row.rule is not None and row.rule["change"] == changed.change
        assert service.export_for_tonight(session, ORG, {})["ideas"] == []


def test_a_confirm_racing_a_late_model_draft_is_refused(factory: sessionmaker[Session]) -> None:
    """The owner sees an interrupted draft and confirms; the late draft lands first (another tab
    or the worker): the confirm must not queue a rule he never read."""
    idea_id = _draft_with_rule(factory)
    with factory() as session:
        _, job = service.request_redraft(session, ORG, USER, idea_id)
        assert job is not None
        row = service.get_idea(session, ORG, idea_id)
        row.draft_started_at = datetime.now(UTC) - service.DRAFT_STALE_AFTER - timedelta(seconds=1)
        session.commit()
    seen = _rev(factory, idea_id)
    error = _race(
        factory,
        idea_id,
        lambda s: service.apply_draft_result(s, job, _result("A late model draft")),
        lambda s: service.confirm_idea(s, ORG, idea_id, revision=seen),
    )
    assert isinstance(error, ConflictError)
    with factory() as session:
        row = service.get_idea(session, ORG, idea_id)
        assert row.status == "draft" and row.rule is not None
        assert row.rule["title"] == "A late model draft" and row.revision == seen + 1


def _fill_cap(factory: sessionmaker[Session], idea_id: uuid.UUID, used: int) -> None:
    with factory() as session:
        now = datetime.now(UTC)
        missing = used - service.drafts_used_today(session, ORG, now)
        session.add_all(
            ResearchIdeaDraftRequestRow(organization_id=ORG, idea_id=idea_id, requested_at=now)
            for _ in range(missing)
        )
        session.commit()


def _cap_race(factory: sessionmaker[Session]) -> tuple[bool, int, service.DraftJob | None]:
    """A starts a draft (one place left under the cap) and holds its transaction open; B asks
    for a draft on another idea meanwhile. Returns (B waited, drafts counted, B's job)."""
    first, second = _draft_with_rule(factory), _draft_with_rule(factory)
    _fill_cap(factory, first, service.DAILY_DRAFT_LIMIT - 1)
    outcome: dict[str, Any] = {}
    started = threading.Event()

    def b() -> None:
        with factory() as session:
            started.set()
            _, outcome["job"] = service.request_redraft(session, ORG, USER, second)

    with factory() as session_a:
        row = service._locked(session_a, ORG, first)
        assert service._start_draft(session_a, row, USER) is not None  # the last place
        thread = threading.Thread(target=b)
        thread.start()
        assert started.wait(5)
        thread.join(0.5)
        waited = thread.is_alive()
        session_a.commit()  # releases the advisory lock
    thread.join(10)
    assert not thread.is_alive()
    with factory() as session:
        used = service.drafts_used_today(session, ORG, datetime.now(UTC))
    return waited, used, outcome.get("job")


def test_parallel_draft_requests_cannot_overshoot_the_daily_cap(
    factory: sessionmaker[Session],
) -> None:
    waited, used, job = _cap_race(factory)
    assert waited, "B must wait for A's per-organization cap lock"
    assert job is None and used == service.DAILY_DRAFT_LIMIT
    with factory() as session:
        assert service.to_idea(service.list_ideas(session, ORG)[0]).draft_error == "daily_limit"


def test_without_the_cap_lock_the_same_race_overshoots(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control for the test above: it is the lock that keeps the count at the cap."""
    monkeypatch.setattr(service, "_lock_draft_cap", lambda _session, _org: None)
    waited, used, job = _cap_race(factory)
    assert not waited and job is not None and used == service.DAILY_DRAFT_LIMIT + 1


def _confirmed(factory: sessionmaker[Session]) -> tuple[uuid.UUID, str]:
    idea_id = _draft_with_rule(factory)
    with factory() as session:
        row = service.confirm_idea(session, ORG, idea_id, revision=_rev(factory, idea_id))
        assert row.confirmed_sha256 is not None
        return idea_id, row.confirmed_sha256


def _apply_body(sha: str) -> ApplyRequestCreate:
    return ApplyRequestCreate.model_validate(
        {
            "confirmed_sha256": sha,
            "result": {
                "run_key": "31:owner-idea:holdout",
                "status": "passed_holdout",
                "timestamp": "2026-12-04T01:10:00Z",
                "diff": 0.06,
                "ci_low": 0.01,
                "ci_high": 0.11,
                "losers_fixed": 4,
                "winners_broken": 1,
                "periods_better": 3,
                "periods_total": 4,
            },
        }
    )


def test_two_apply_requests_racing_leave_one_open(factory: sessionmaker[Session]) -> None:
    idea_id, sha = _confirmed(factory)

    def ask(session: Session) -> object:
        return apply_service.create_apply_request(
            session, organization_id=ORG, user_id=USER, idea_id=idea_id, body=_apply_body(sha)
        )

    error = _race(factory, idea_id, ask, ask)
    assert isinstance(error, ConflictError)
    with factory() as session:
        rows = list(session.scalars(select(ResearchIdeaApplyRequestRow)))
        assert [r.status for r in rows] == ["open"]
        # The partial unique index holds even if the service check were bypassed.
        session.add(
            ResearchIdeaApplyRequestRow(
                organization_id=ORG,
                idea_id=idea_id,
                user_id=USER,
                confirmed_sha256=sha,
                result_run_key="31:owner-idea:holdout",
                result_status="passed_holdout",
                result={},
                status="open",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        exported = apply_service.export_apply_requests(session, ORG)
        assert exported["open_total"] == 1 and exported["requests"][0]["idea_id"] == str(idea_id)
