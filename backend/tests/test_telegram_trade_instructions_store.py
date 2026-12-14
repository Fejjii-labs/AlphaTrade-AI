"""Postgres store and end-to-end inbound handling for Telegram trade instructions."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.telegram_trade_instructions.inbound import (
    InstructionRecipient,
    TradeInstructionInbound,
)
from app.telegram_trade_instructions.replay import DbReplayLedger
from app.telegram_trade_instructions.store import InstructionStore
from tests.test_telegram_trade_instructions_inbound import (
    FakeExecutor,
    FakeReplier,
    _settings,
)

NOW = datetime(2026, 12, 6, 14, 30, tzinfo=UTC)


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    url = os.getenv("PHASE1_POSTGRES_URL") or os.getenv("AT028_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a disposable PHASE1_POSTGRES_URL or AT028_POSTGRES_URL")
    from tests.support.postgres_template import clone_database, drop_clone

    engine = clone_database(url)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid4(), user=uuid4())
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    w.store = InstructionStore(w.factory)
    yield w
    drop_clone(engine)


def _claim(w: SimpleNamespace, update_id: int, instruction_id: UUID | None = None) -> object:
    return w.store.claim_update(
        instruction_id=instruction_id or uuid4(),
        organization_id=w.org,
        user_id=w.user,
        bot_id="bot",
        update_id=update_id,
        message_id="m",
        received_at=NOW,
        raw_text="long ETH now sl 3120",
    )


def test_state_side_and_user_are_constrained(world: SimpleNamespace) -> None:
    from sqlalchemy.exc import IntegrityError

    identity = _claim(world, 5)
    for bad in ({"state": "bogus"}, {"side": "up"}, {"kind": "later"}, {"outcome": "x"}):
        with pytest.raises(IntegrityError):
            world.store.record(identity, **bad)
    with pytest.raises(IntegrityError):
        world.store.claim_update(
            instruction_id=uuid4(),
            organization_id=world.org,
            user_id=uuid4(),
            bot_id="bot",
            update_id=6,
            message_id="m",
            received_at=NOW,
            raw_text="list",
        )


def test_a_reserved_instruction_id_creates_one_row(world: SimpleNamespace) -> None:
    """Replay protection is the ledger claim; the row only refuses a reused reservation.
    The update id is provenance: it no longer has to be unique."""

    reserved = uuid4()
    assert _claim(world, 11, reserved) == reserved
    assert _claim(world, 11, reserved) is None
    assert _claim(world, 11) is not None
    with world.factory() as session:
        assert len(session.scalars(select(TelegramTradeInstructionRow)).all()) == 2


def test_transition_is_compare_and_set(world: SimpleNamespace) -> None:
    identity = _claim(world, 21)
    world.store.record(
        identity,
        outcome="instruction",
        state="armed",
        coin="ETH",
        side="long",
        kind="level",
        level=Decimal("3180"),
        stop=Decimal("3120"),
        trigger_direction="rises_to",
        expires_at=NOW + timedelta(hours=1),
    )
    views = world.store.open_views(world.org)
    assert [(v.coin, v.state, v.stop) for v in views] == [("ETH", "armed", Decimal("3120"))]
    assert world.store.open_views(world.org, coin="BTC") == []
    assert world.store.due_expired(now=NOW) == []
    assert world.store.due_expired(now=NOW + timedelta(hours=2)) == [(identity, world.org)]
    other_org = uuid4()
    kwargs = {"from_states": ("armed",), "to_state": "cancelled", "at": NOW}
    assert not world.store.transition(identity, organization_id=other_org, **kwargs)
    assert world.store.transition(identity, organization_id=world.org, finished=True, **kwargs)
    assert not world.store.transition(identity, organization_id=world.org, **kwargs)
    world.store.add_latency(identity, {"parsed": 1})
    world.store.add_latency(identity, {"replied": 40})
    with world.factory() as session:
        row = session.get(TelegramTradeInstructionRow, identity)
        assert row is not None
        assert row.state == "cancelled" and row.finished_at is not None
        assert row.latency_ms == {"parsed": 1, "replied": 40}


def test_inbound_end_to_end_on_postgres(world: SimpleNamespace) -> None:
    replier = FakeReplier()
    executor = FakeExecutor()
    inbound = TradeInstructionInbound(
        settings=_settings(),
        store=world.store,
        replier=replier,
        recipient=InstructionRecipient(
            organization_id=world.org, user_id=world.user, bot_id="bot", chat_id="42"
        ),
        executor=executor,
        clock=lambda: NOW,
        ledger=DbReplayLedger(world.factory),
    )
    assert inbound.handle_message(update_id=1, message_id="m1", text="long ETH @3180 sl 3120")
    assert inbound.handle_message(update_id=1, message_id="m1", text="long ETH @3180 sl 3120")
    assert inbound.handle_message(update_id=2, message_id="m2", text="cancel eth")
    assert len(executor.armed) == 1 and len(executor.cancelled) == 1
    assert len(replier.sent) == 2
    assert replier.sent[0][0].startswith("✅ Armed: ETH long")
    assert replier.sent[1][0].startswith("Cancelled: ETH long, rises to 3180, stop 3120")
    with world.factory() as session:
        rows = session.scalars(
            select(TelegramTradeInstructionRow).order_by(
                TelegramTradeInstructionRow.telegram_update_id
            )
        ).all()
        assert [(r.outcome, r.state) for r in rows] == [
            ("instruction", "cancelled"),
            ("cancel", "answered"),
        ]
        armed = rows[0]
        assert armed.parsed is not None and armed.parsed["stop"] == "3120"
        assert armed.plan is not None and armed.plan["reference_source"] == "fake"
        assert armed.risk_usd == Decimal("50")
        assert armed.venue_algo_id == "algo-1"
        assert armed.parser == "grammar" and armed.prompt_sha256 is None
        assert {"parsed", "validated", "armed", "replied"} <= set(armed.latency_ms)


def _armed_row(w: SimpleNamespace, update_id: int, *, expires_at: datetime) -> object:
    identity = _claim(w, update_id)
    w.store.record(
        identity,
        outcome="instruction",
        state="armed",
        coin="ETH",
        side="long",
        kind="level",
        level=Decimal("3180"),
        stop=Decimal("3120"),
        trigger_direction="rises_to",
        expires_at=expires_at,
    )
    return identity


def test_trigger_cas_wins_once_under_concurrency_and_not_after_expiry(
    world: SimpleNamespace,
) -> None:
    """Second review: armed -> triggered is one row-locked UPDATE; racers lose."""

    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    identity = _armed_row(world, 31, expires_at=NOW + timedelta(hours=1))
    barrier = Barrier(6)

    def trigger(_: int) -> bool:
        barrier.wait()
        return bool(
            world.store.transition(
                identity,
                organization_id=world.org,
                from_states=("armed",),
                to_state="triggered",
                at=NOW,
                unexpired_at=NOW,
            )
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sorted(pool.map(trigger, range(6))) == [False] * 5 + [True]
    expired = _armed_row(world, 32, expires_at=NOW + timedelta(minutes=5))
    later = NOW + timedelta(minutes=6)
    assert not world.store.transition(
        expired,
        organization_id=world.org,
        from_states=("armed",),
        to_state="triggered",
        at=later,
        unexpired_at=later,
    )
    assert [row.instruction_id for row in world.store.armed_rows(world.org, now=NOW)] == [expired]
    assert world.store.armed_rows(world.org, now=later) == []


def test_an_armed_row_round_trips_into_the_same_plan(world: SimpleNamespace) -> None:
    from app.telegram_trade_instructions.rehydrate import armed_plan_from_row

    executor = FakeExecutor()
    inbound = TradeInstructionInbound(
        settings=_settings(),
        store=world.store,
        replier=FakeReplier(),
        recipient=InstructionRecipient(
            organization_id=world.org, user_id=world.user, bot_id="bot", chat_id="42"
        ),
        executor=executor,
        clock=lambda: NOW,
    )
    assert inbound.handle_message(
        update_id=41, message_id="m", text="short ETH @3180 sl 3220 tp 3100 risk 0.5R exp 4h"
    )
    (original,) = executor.armed
    (row,) = world.store.armed_rows(world.org, now=NOW)
    assert row.armed_at == NOW and row.risk_usd == Decimal("25")
    plan = armed_plan_from_row(
        parsed=row.parsed,
        plan=row.plan,
        trigger_direction=row.trigger_direction,
        expires_at=row.expires_at,
    )
    assert plan.instruction == original.instruction
    assert plan.targets == original.targets and plan.expires_at == original.expires_at
    assert (plan.entry_reference, plan.stop, plan.risk) == (
        original.entry_reference,
        original.stop,
        original.risk,
    )
