"""Owner stop move and close-at-level request records (audit events on the command)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import pytest

from app.db.models import ExecutionCommand
from app.services.demo_close_requests import demo_close_state, open_demo_close_request
from app.services.demo_owner_requests import (
    close_at_request,
    owner_stop_requests,
    request_close_at,
    request_owner_stop_move,
    trigger_close_at,
)
from tests.test_demo_close_requests_api import ACCOUNT, NOW, _seed_trade
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env

D = Decimal


@pytest.fixture
def env() -> Iterator[Env]:
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
    )


def _command(env: Env) -> ExecutionCommand:
    command_id = _seed_trade(env)
    with env.factory() as session:
        command = session.get(ExecutionCommand, command_id)
        assert command is not None
        session.expunge(command)
        return command


def test_stop_move_requests_are_sequenced_and_a_replay_records_nothing(env: Env) -> None:
    command = _command(env)
    with env.factory() as session:
        assert (
            request_owner_stop_move(
                session, command=command, user_id=SOFIEN_USER, stop=D("98"), source_key="tg:1"
            )
            == 1
        )
        assert (
            request_owner_stop_move(
                session, command=command, user_id=SOFIEN_USER, stop=D("98"), source_key="tg:1"
            )
            == 1
        )
        assert (
            request_owner_stop_move(
                session, command=command, user_id=SOFIEN_USER, breakeven=True, source_key="tg:2"
            )
            == 2
        )
        session.commit()
        requests = owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command.id)
    assert [(r.sequence, r.stop, r.breakeven) for r in requests] == [
        (1, D("98"), False),
        (2, None, True),
    ]


def test_close_at_is_latest_wins_cancellable_and_triggers_once(env: Env) -> None:
    command = _command(env)
    with env.factory() as session:
        request_close_at(
            session, command=command, user_id=SOFIEN_USER, level=D("110"), direction="above"
        )
        request_close_at(
            session, command=command, user_id=SOFIEN_USER, level=D("112"), direction="above"
        )
        session.commit()
        request = close_at_request(session, organization_id=SOFIEN_ORG, command_id=command.id)
        assert request is not None and request.level == D("112") and request.sequence == 2
        assert not trigger_close_at(
            session, command=command, request=request, mark=D("111"), at=NOW
        )
        assert trigger_close_at(
            session, command=command, request=request, mark=D("112.5"), at=NOW, symbol="SOLUSDT"
        )
        session.commit()
        state = demo_close_state(session, organization_id=SOFIEN_ORG, command_id=command.id)
        assert state.open and state.sequence == 1
        # Used: never re-requested, even after that close is refused or finished.
        assert close_at_request(session, organization_id=SOFIEN_ORG, command_id=command.id) is None
        assert not trigger_close_at(
            session, command=command, request=request, mark=D("113"), at=NOW
        )


def test_close_at_cancel(env: Env) -> None:
    command = _command(env)
    with env.factory() as session:
        request_close_at(
            session, command=command, user_id=SOFIEN_USER, level=D("90"), direction="below"
        )
        request_close_at(session, command=command, user_id=SOFIEN_USER, level=None)
        session.commit()
        assert close_at_request(session, organization_id=SOFIEN_ORG, command_id=command.id) is None


def test_an_open_close_request_is_not_doubled(env: Env) -> None:
    command = _command(env)
    with env.factory() as session:
        first = open_demo_close_request(
            session, command=command, symbol="SOLUSDT", user_id=SOFIEN_USER
        )
        second = open_demo_close_request(
            session, command=command, symbol="SOLUSDT", user_id=SOFIEN_USER
        )
        session.commit()
    assert first.sequence == second.sequence == 1


@pytest.mark.parametrize(("stop", "breakeven"), [(None, False), (D("0"), False)])
def test_a_stop_request_needs_one_positive_level(
    env: Env, stop: Decimal | None, breakeven: bool
) -> None:
    command = _command(env)
    with env.factory() as session, pytest.raises(ValueError):
        request_owner_stop_move(
            session, command=command, user_id=SOFIEN_USER, stop=stop, breakeven=breakeven
        )


def test_a_skipped_stop_request_is_recorded_once_and_is_not_a_request(env: Env) -> None:
    from app.services.demo_owner_requests import (
        owner_stop_skips,
        pending_owner_stop_request,
        record_owner_stop_skip,
    )

    command = _command(env)
    with env.factory() as session:
        request_owner_stop_move(session, command=command, user_id=SOFIEN_USER, stop=D("98"))
        request_owner_stop_move(session, command=command, user_id=SOFIEN_USER, stop=D("93"))
        session.commit()
        requests = owner_stop_requests(
            session, organization_id=command.organization_id, command_id=command.id
        )
        assert [r.sequence for r in requests] == [1, 2]
        # Request 1 is applied by the ladder, request 2 is waiting: it is the pending one.
        pending = pending_owner_stop_request(
            session, command=command, applied_keys=frozenset({"owner:1"})
        )
        assert pending is not None and pending.sequence == 2
        assert record_owner_stop_skip(
            session, command=command, request=requests[1], reason="not_tighter", detail="x"
        )
        assert not record_owner_stop_skip(
            session, command=command, request=requests[1], reason="not_tighter", detail="x"
        )
        session.commit()
        assert owner_stop_skips(
            session, organization_id=command.organization_id, command_id=command.id
        ) == {2: "not_tighter"}
        # The answer is not a request: still two requests, none pending, next sequence is 3.
        again = owner_stop_requests(
            session, organization_id=command.organization_id, command_id=command.id
        )
        assert [r.sequence for r in again] == [1, 2]
        assert (
            pending_owner_stop_request(
                session, command=command, applied_keys=frozenset({"owner:1"})
            )
            is None
        )
        assert (
            request_owner_stop_move(session, command=command, user_id=SOFIEN_USER, stop=D("99"))
            == 3
        )
