"""Telegram owner memory across a fresh start: replay ledger, save race, trade references.

PostgreSQL tests use the disposable fixture database (``PHASE1_POSTGRES_URL`` or
``AT028_POSTGRES_URL``) and run the real fresh-start purge through its connection seam.
Telegram, the venue and the model are fakes.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Organization, User
from app.db.telegram_conversation import TelegramConversationStateRow
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.db.telegram_update_replay import TelegramUpdateReplayRow
from app.telegram_conversation.brain import ConversationBrain
from app.telegram_conversation.intents import default_registry
from app.telegram_conversation.router import RESTATE, ConversationRouter
from app.telegram_conversation.services import ConversationServices
from app.telegram_conversation.snapshot import SnapshotBuilder
from app.telegram_conversation.state import (
    PENDING_TTL,
    ConversationState,
    DbConversationStore,
    InMemoryConversationStore,
    Pending,
)
from app.telegram_conversation.trade_refs import TradeRef, instruction, journal_trade
from app.telegram_trade_instructions.inbound import (
    InstructionRecipient,
    TradeInstructionInbound,
)
from app.telegram_trade_instructions.replay import DbReplayLedger, prune_replay_ledger
from app.telegram_trade_instructions.store import InstructionStore
from tests.support.postgres_persistence import phase7_plan_session_factory, requires_postgres
from tests.test_telegram_conversation import (
    ConversationExecutor,
    FakeModel,
    decision,
    make_chat,
    price_stop,
    trade,
)
from tests.test_telegram_trade_instructions_inbound import Clock, FakeReplier, _settings

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fresh_start_purge.py"
_spec = importlib.util.spec_from_file_location("fresh_start_purge_tg", SCRIPT)
assert _spec and _spec.loader
purge = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = purge  # dataclasses resolve annotations through it
_spec.loader.exec_module(purge)

# The purge needs an operator with --execute and a BloFin demo reader (fake: flat account).
_EXECUTE = purge.PurgeOptions(execute=True, operator="test-operator")


def _flat_venue() -> Any:
    return purge.VenueState(open_orders=0, algo_orders=0, tpsl_orders=0, positions=0)


# ---------------------------------------------------------------- in-memory contract


def _turn_texts(state: ConversationState) -> list[str]:
    return [turn.text for turn in state.turns]


def test_in_memory_save_appends_to_the_current_tail_and_stale_saves_clear_pending() -> None:
    store = InMemoryConversationStore()
    now = datetime(2026, 12, 14, tzinfo=UTC)
    first, second = store.load(now), store.load(now)
    first.remember("owner", "a1", now)
    first.remember("bot", "a2", now)
    first.pending = Pending("trade", {}, "src", "a2", now + PENDING_TTL)
    second.remember("owner", "b1", now)
    second.remember("bot", "b2", now)
    second.pending = Pending("trade", {}, "src", "b2", now + PENDING_TTL)
    store.save(first, now)
    store.save(second, now)  # loaded before the first save: stale
    loaded = store.load(now)
    assert _turn_texts(loaded) == ["a1", "a2", "b1", "b2"]
    assert loaded.pending is None  # never a question based on stale history


def test_in_memory_pending_is_consumed_exactly_once() -> None:
    store = InMemoryConversationStore()
    now = datetime(2026, 12, 14, tzinfo=UTC)
    state = store.load(now)
    state.remember("bot", "Where should the stop go?", now)
    state.pending = Pending("trade", {}, "src", "Where should the stop go?", now + PENDING_TTL)
    store.save(state, now)
    a, b = store.load(now), store.load(now)
    assert a.pending is not None and b.pending is not None
    assert store.consume_pending(a.revision) is not None
    assert store.consume_pending(b.revision) is None
    assert store.load(now).pending is None


def test_in_memory_load_drops_legacy_and_unresolvable_turns() -> None:
    gone, kept = instruction(uuid4()), journal_trade(uuid4())
    store = InMemoryConversationStore(resolver=lambda refs: refs - {gone})
    now = datetime(2026, 12, 14, tzinfo=UTC)
    state = store.load(now)
    state.remember("owner", "hello", now)  # [] : independent
    state.remember("owner", "my ETH trade", now, [kept])
    state.remember("owner", "both", now, [kept, gone])  # one missing: whole turn out
    store.save(state, now)
    assert _turn_texts(store.load(now)) == ["hello", "my ETH trade"]


def test_two_updates_answering_one_question_act_once() -> None:
    """Both messages loaded the same pending question; only the first may act on it."""

    chat = make_chat(executor=ConversationExecutor(state="entered"))
    chat.say("long ETH now", trade())  # the brain asks for the stop
    assert chat.pending is not None
    stale = chat.state.load(chat.clock.now)
    # The first answer consumes the question and places the order.
    reply = chat.say("stop at 1467", trade(stop=price_stop("1467")))
    assert reply.startswith("✅")
    assert len(chat.executor.armed) == 1
    # A second update that had loaded the same revision cannot consume it again.
    assert chat.state.consume_pending(stale.revision) is None


def test_router_restates_when_the_question_was_taken_meanwhile() -> None:
    chat = make_chat(executor=ConversationExecutor(state="entered"))
    chat.say("long ETH now", trade())
    original = chat.state.consume_pending

    def taken(revision: int) -> int | None:
        original(revision)  # another update took it first
        return None

    chat.state.consume_pending = taken  # type: ignore[method-assign]
    reply = chat.say("stop at 1467", trade(stop=price_stop("1467")))
    assert reply == RESTATE
    assert chat.executor.armed == []


# ---------------------------------------------------------------- router references


def _turn_refs(chat: Any) -> list[tuple[str, tuple[TradeRef, ...] | None]]:
    return [(t.text, t.trade_ids) for t in chat.state.load(chat.clock.now).turns]


def test_router_tags_trade_turns_with_server_refs() -> None:
    chat = make_chat(executor=ConversationExecutor(state="armed"))
    # Independent chit-chat with nothing open: a verified empty list.
    chat.say("hi there", decision(action="chat", intent=None, reply="Hello!"))
    assert _turn_refs(chat)[-2:] == [("hi there", ()), ("Hello!", ())]

    # An armed entry: both turns cite the instruction row (no journal trade yet).
    chat.say("long ETH @1480 sl 1460")
    (row,) = chat.rows
    armed = (instruction(row.id),)
    assert [refs for _, refs in _turn_refs(chat)[-2:]] == [armed, armed]

    # A question while it is armed: the model saw it in the snapshot, so it is cited,
    # but the model payload carries no id.
    chat.say("how is it going?", decision(action="answer", intent=None, reply="Armed."))
    assert [refs for _, refs in _turn_refs(chat)[-2:]] == [armed, armed]
    _, payload, _ = chat.model.calls[-1]
    assert str(row.id) not in json.dumps(payload)

    # List: the listed instructions.
    chat.say("list")
    assert [refs for _, refs in _turn_refs(chat)[-2:]] == [armed, armed]


def test_snapshot_moves_journal_ids_out_of_the_model_data() -> None:
    trade_id = uuid4()
    chat = make_chat()
    services = ConversationServices(chat.inbound)
    builder = SnapshotBuilder(
        services=services,
        clock=chat.clock,
        positions=lambda: [
            {
                "_journal_trade_id": trade_id,
                "coin": "ETH",
                "side": "long",
                "entry": "1",
                "stop": "0.9",
            }
        ],
    )
    snapshot = builder.build(set())
    assert snapshot.refs == (journal_trade(trade_id),)
    assert str(trade_id) not in json.dumps(snapshot.data, default=str)


# ---------------------------------------------------------------- PostgreSQL


class PgWorld:
    def __init__(self) -> None:
        self.factory: sessionmaker[Session] = phase7_plan_session_factory()
        bind = self.factory.kw["bind"]
        assert isinstance(bind, Engine)
        self.engine = bind
        self.org, self.user = uuid4(), uuid4()
        with self.factory() as session:
            self.add_owner(session, self.org, self.user)
            session.commit()
        self.recipient = InstructionRecipient(
            organization_id=self.org, user_id=self.user, bot_id="bot", chat_id="42"
        )

    @staticmethod
    def add_owner(session: Session, org: UUID, user: UUID) -> None:
        session.add(Organization(id=org, name=f"org {org}"))
        session.add(User(id=user, email=f"{user}@example.com", hashed_password="x"))
        session.flush()

    def count(self, table: str) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one())

    def purge(self) -> Any:
        lines: list[str] = []
        with self.engine.connect() as conn:
            outcome = purge.purge_transaction(
                conn, _EXECUTE, out=lines.append, venue_reader=_flat_venue
            )
        assert outcome.code == 0, lines
        return outcome

    def store(self, user: UUID | None = None, org: UUID | None = None) -> DbConversationStore:
        return DbConversationStore(
            self.factory,
            organization_id=org or self.org,
            user_id=user or self.user,
            bot_id="bot",
            chat_id="42",
        )

    def instruction_row(self, *, org: UUID | None = None, user: UUID | None = None) -> UUID:
        identity = uuid4()
        with self.factory() as session:
            session.add(
                TelegramTradeInstructionRow(
                    id=identity,
                    organization_id=org or self.org,
                    user_id=user or self.user,
                    bot_id="bot",
                    telegram_update_id=abs(hash(identity)) % 10**9,
                    received_at=datetime.now(UTC),
                    raw_text="long ETH @3180 sl 3120",
                    parser="grammar",
                    outcome="instruction",
                    state="refused",
                    latency_ms={},
                )
            )
            session.commit()
        return identity


@pytest.fixture
def pg() -> PgWorld:
    return PgWorld()


class Handler:
    """A freshly built owner-chat handler on the durable stores (what a restart builds)."""

    def __init__(self, world: PgWorld, *, conversation: bool, model: FakeModel) -> None:
        self.replier = FakeReplier()
        self.executor = ConversationExecutor(price="3150", state="entered")
        self.model = model
        clock = Clock()
        self.inbound = TradeInstructionInbound(
            settings=_settings(telegram_conversation_enabled=conversation),
            store=InstructionStore(world.factory),
            replier=self.replier,
            recipient=world.recipient,
            executor=self.executor,
            clock=clock,
            ledger=DbReplayLedger(world.factory),
        )
        if conversation:
            registry = default_registry()
            self.inbound.attach_conversation(
                ConversationRouter(
                    inbound=self.inbound,
                    brain=ConversationBrain(registry, complete=model),
                    registry=registry,
                    store=world.store(),
                    snapshots=SnapshotBuilder(
                        services=ConversationServices(self.inbound),
                        clock=clock,
                        hold_reason=self.executor.trading_hold_reason,
                    ),
                    clock=clock,
                )
            )

    def send(self, update_id: int, text_: str) -> bool:
        return self.inbound.handle_message(update_id=update_id, message_id="m", text=text_)


_LEGACY_TEXT = "long ETH now sl 3120"
_CHAT_TEXT = "long ethereum now, stop at 3120"


@requires_postgres
@pytest.mark.parametrize(
    ("first_conversation", "second_conversation", "message"),
    [
        (True, True, _CHAT_TEXT),  # through the model
        (False, False, _LEGACY_TEXT),  # the legacy grammar path
        (True, False, _LEGACY_TEXT),  # the flag flipped off between deliveries
        (False, True, _LEGACY_TEXT),  # and on
    ],
)
def test_wipe_and_redeliver_same_update_does_not_execute(
    pg: PgWorld, first_conversation: bool, second_conversation: bool, message: str
) -> None:
    def text_for(_conversation: bool) -> str:
        return message

    model = FakeModel(trade(stop=price_stop("3120")))
    first = Handler(pg, conversation=first_conversation, model=model)
    assert first.send(7, text_for(first_conversation))
    assert len(first.executor.armed) == 1 and len(first.replier.sent) == 1
    with pg.factory() as session:
        (instruction_id,) = session.scalars(select_ids())
    ledger = DbReplayLedger(pg.factory)
    assert ledger.claimed(bot_id="bot", chat_id="42", update_id=7) == instruction_id

    pg.purge()  # the real fresh-start mutation
    assert pg.count("telegram_trade_instructions") == 0

    replay_model = FakeModel(trade(stop=price_stop("3120")))
    rebuilt = Handler(pg, conversation=second_conversation, model=replay_model)
    # The identical update, injected straight into the rebuilt handler.
    assert rebuilt.send(7, text_for(first_conversation)) is True
    assert rebuilt.executor.armed == []
    assert rebuilt.replier.sent == []
    assert replay_model.calls == []
    assert pg.count("telegram_trade_instructions") == 0
    assert ledger.claimed(bot_id="bot", chat_id="42", update_id=7) == instruction_id

    # A new update still executes against the fake executor.
    assert rebuilt.send(8, text_for(second_conversation))
    assert len(rebuilt.executor.armed) == 1
    assert pg.count("telegram_trade_instructions") == 1


def select_ids() -> Any:
    from sqlalchemy import select

    return select(TelegramTradeInstructionRow.id)


@requires_postgres
def test_concurrent_replay_claim_has_one_winner(pg: PgWorld) -> None:
    barrier = threading.Barrier(2)
    results: list[object] = []

    def claim() -> None:
        ledger = DbReplayLedger(pg.factory)
        barrier.wait()
        results.append(ledger.claim(bot_id="bot", chat_id="42", update_id=99))

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(result is not None for result in results) == 1
    assert pg.count("telegram_update_replay_ledger") == 1


@requires_postgres
def test_replay_ledger_age_pruning_and_purge_keeps_it(pg: PgWorld) -> None:
    ledger = DbReplayLedger(pg.factory)
    assert ledger.claim(bot_id="bot", chat_id="42", update_id=1) is not None
    assert ledger.claim(bot_id="bot", chat_id="42", update_id=2) is not None
    with pg.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE telegram_update_replay_ledger SET claimed_at = now() - interval '8 days' "
                "WHERE update_id = 1"
            )
        )
    pg.purge()
    assert pg.count("telegram_update_replay_ledger") == 2  # KEEP
    assert prune_replay_ledger(ledger, now=datetime.now(UTC)) == 1
    assert ledger.claimed(bot_id="bot", chat_id="42", update_id=1) is None
    assert ledger.claimed(bot_id="bot", chat_id="42", update_id=2) is not None


@requires_postgres
def test_instruction_replay_after_ledger_prune_has_no_effect(pg: PgWorld) -> None:
    first = Handler(pg, conversation=False, model=FakeModel())
    assert first.send(7, _LEGACY_TEXT)
    assert len(first.executor.armed) == len(first.replier.sent) == 1
    ledger = DbReplayLedger(pg.factory)
    original = ledger.claimed(bot_id="bot", chat_id="42", update_id=7)
    assert original is not None
    assert prune_replay_ledger(ledger, now=datetime.now(UTC) + timedelta(days=8)) == 1

    rebuilt = Handler(pg, conversation=False, model=FakeModel())
    assert rebuilt.send(7, _LEGACY_TEXT)
    assert rebuilt.executor.armed == []
    assert rebuilt.replier.sent == []
    fresh_claim = ledger.claimed(bot_id="bot", chat_id="42", update_id=7)
    assert fresh_claim is not None and fresh_claim != original
    assert pg.count("telegram_trade_instructions") == 1


def _concurrently(*actions: Callable[[], object]) -> list[object]:
    barrier = threading.Barrier(len(actions))
    results: list[object] = [None] * len(actions)
    errors: list[BaseException] = []

    def run(index: int, action: Callable[[], object]) -> None:
        try:
            barrier.wait()
            results[index] = action()
        except BaseException as exc:  # surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i, a)) for i, a in enumerate(actions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    return results


@requires_postgres
def test_concurrent_conversation_saves_preserve_both_turn_pairs(pg: PgWorld) -> None:
    now = datetime.now(UTC)
    a_store, b_store = pg.store(), pg.store()
    base = a_store.load(now)
    base.remember("owner", "start", now)
    a_store.save(base, now)

    a, b = a_store.load(now), b_store.load(now)  # both from the same revision
    assert a.revision == b.revision
    for state, tag in ((a, "a"), (b, "b")):
        state.remember("owner", f"{tag}1", now)
        state.remember("bot", f"{tag}2", now)
        state.pending = Pending("trade", {}, "src", f"{tag}2", now + PENDING_TTL)
    _concurrently(lambda: a_store.save(a, now), lambda: b_store.save(b, now))
    loaded = a_store.load(now)
    texts = _turn_texts(loaded)
    assert texts[0] == "start" and sorted(texts[1:]) == ["a1", "a2", "b1", "b2"]
    assert {tuple(texts[1:3]), tuple(texts[3:5])} == {("a1", "a2"), ("b1", "b2")}
    # Exactly one save was stale: its pending was not written.
    assert loaded.pending is None or loaded.pending.question in {"a2", "b2"}


@requires_postgres
def test_concurrent_followups_consume_pending_once(pg: PgWorld) -> None:
    now = datetime.now(UTC)
    store = pg.store()
    state = store.load(now)
    state.remember("bot", "Where should the stop go?", now)
    state.pending = Pending("trade", {}, "src", "Where should the stop go?", now + PENDING_TTL)
    store.save(state, now)
    a, b = pg.store().load(now), pg.store().load(now)
    assert a.pending is not None and b.pending is not None
    results = _concurrently(
        lambda: pg.store().consume_pending(a.revision),
        lambda: pg.store().consume_pending(b.revision),
    )
    assert sum(result is not None for result in results) == 1
    assert store.load(now).pending is None


@requires_postgres
def test_load_filters_missing_or_out_of_scope_trade_refs(pg: PgWorld) -> None:
    now = datetime.now(UTC)
    other_org, other_user = uuid4(), uuid4()
    with pg.factory() as session:
        PgWorld.add_owner(session, other_org, other_user)
        session.commit()
    mine = instruction(pg.instruction_row())
    foreign = instruction(pg.instruction_row(org=other_org, user=other_user))
    missing = journal_trade(uuid4())
    store = pg.store()
    state = store.load(now)
    state.remember("owner", "independent", now)
    state.remember("owner", "mine", now, [mine])
    state.remember("owner", "foreign", now, [foreign])
    state.remember("owner", "mine and missing", now, [mine, missing])
    store.save(state, now)
    with pg.engine.begin() as conn:  # a legacy turn written by the old code
        conn.execute(
            text(
                "UPDATE telegram_conversation_state SET turns = (turns::jsonb || "
                '\'[{"role": "owner", "text": "legacy", "at": "x"}]\'::jsonb)::json'
            )
        )
    assert _turn_texts(store.load(now)) == ["independent", "mine"]


@requires_postgres
def test_a_relinked_chat_does_not_inherit_the_previous_owners_memory(pg: PgWorld) -> None:
    now = datetime.now(UTC)
    store = pg.store()
    state = store.load(now)
    state.remember("owner", "secret plan", now)
    state.remember("bot", "Which coin?", now)
    state.pending = Pending("trade", {}, "src", "Which coin?", now + PENDING_TTL)
    store.save(state, now)
    new_user = uuid4()
    with pg.factory() as session:
        session.add(User(id=new_user, email=f"{new_user}@example.com", hashed_password="x"))
        session.commit()
    relinked = pg.store(user=new_user)
    loaded = relinked.load(now)
    assert loaded.turns == [] and loaded.pending is None
    assert relinked.consume_pending(loaded.revision) is None
    loaded.remember("owner", "hello", now)
    relinked.save(loaded, now)
    assert _turn_texts(relinked.load(now)) == ["hello"]
    assert pg.store().load(now).turns == []  # the old owner sees nothing either


def _conversation_row(pg: PgWorld, turns: list[dict[str, Any]], *, pending: bool) -> None:
    with pg.factory() as session:
        session.add(
            TelegramConversationStateRow(
                organization_id=pg.org,
                user_id=pg.user,
                bot_id="bot",
                chat_id="42",
                last_update_id=0,
                recent_update_ids=[],
                turns=turns,
                pending={"intent": "trade", "args": {}, "question": "q"} if pending else None,
                pending_expires_at=datetime.now(UTC) + PENDING_TTL if pending else None,
            )
        )
        session.commit()


def _turn(text_: str, refs: list[TradeRef] | None) -> dict[str, Any]:
    data: dict[str, Any] = {"role": "owner", "text": text_, "at": "2026-12-14T00:00:00+00:00"}
    if refs is not None:
        data["trade_ids"] = [ref.to_json() for ref in refs]
    return data


@requires_postgres
def test_fresh_start_sanitizes_conversation_after_truncate(pg: PgWorld) -> None:
    linked = instruction(pg.instruction_row())
    _conversation_row(
        pg,
        [
            _turn("legacy", None),
            _turn("independent", []),
            _turn("about a wiped trade", [linked]),
            {"role": "owner", "text": "malformed", "trade_ids": "nope"},
        ],
        pending=True,
    )
    _, dry = _dry_run(pg)
    assert any("predicted surviving (independent) turns=1" in line for line in dry)
    pg.purge()
    with pg.factory() as session:
        row = session.query(TelegramConversationStateRow).one()
        assert row.pending is None and row.pending_expires_at is None
        assert [t["text"] for t in row.turns] == ["independent"]
    assert pg.count("telegram_conversation_state") == 1


@requires_postgres
def test_sanitizer_keeps_a_valid_survivor_and_drops_cross_scope_refs(pg: PgWorld) -> None:
    """The sanitize statement alone (no truncate): a reference that still exists in the
    row's scope survives; one missing or foreign reference drops the whole turn."""

    other_org, other_user = uuid4(), uuid4()
    with pg.factory() as session:
        PgWorld.add_owner(session, other_org, other_user)
        session.commit()
    mine = instruction(pg.instruction_row())
    foreign = instruction(pg.instruction_row(org=other_org, user=other_user))
    _conversation_row(
        pg,
        [
            _turn("valid", [mine]),
            _turn("foreign", [foreign]),
            _turn("one missing", [mine, journal_trade(uuid4())]),
        ],
        pending=False,
    )
    with pg.engine.begin() as conn:
        conn.execute(text(purge.SANITIZE_SQL["telegram_conversation_state"]))
        left = conn.execute(text("SELECT turns FROM telegram_conversation_state")).scalar_one()
        assert (
            conn.execute(text(purge.SANITIZE_CHECK_SQL["telegram_conversation_state"])).scalar_one()
            == 0
        )
    assert [t["text"] for t in left] == ["valid"]


@requires_postgres
def test_sanitize_verification_failure_rolls_back(
    pg: PgWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    _conversation_row(pg, [_turn("legacy", None)], pending=True)
    monkeypatch.setitem(purge.SANITIZE_SQL, "telegram_conversation_state", "SELECT 1")
    lines: list[str] = []
    with pg.engine.connect() as conn:
        outcome = purge.purge_transaction(
            conn, _EXECUTE, out=lines.append, venue_reader=_flat_venue
        )
    assert outcome.code == 3
    assert any("still holds pending or unverifiable turns" in line for line in lines)
    with pg.factory() as session:
        row = session.query(TelegramConversationStateRow).one()
        assert row.pending is not None and len(row.turns) == 1


def _dry_run(pg: PgWorld) -> tuple[Any, list[str]]:
    lines: list[str] = []
    with pg.engine.connect() as conn:
        outcome = purge.purge_transaction(conn, purge.PurgeOptions(), out=lines.append)
    return outcome, lines


@requires_postgres
def test_purge_refuses_without_the_replay_ledger(pg: PgWorld) -> None:
    with pg.engine.begin() as conn:
        conn.execute(text("DROP TABLE telegram_update_replay_ledger"))
    lines: list[str] = []
    with pg.engine.connect() as conn:
        outcome = purge.purge_transaction(
            conn, _EXECUTE, out=lines.append, venue_reader=_flat_venue
        )
    assert outcome.code == 2
    assert any("telegram_update_replay_ledger" in line for line in lines)


def test_ledger_model_is_keep_and_has_no_foreign_keys() -> None:
    assert purge.dispositions_of("telegram_update_replay_ledger") == ["KEEP"]
    assert purge.dispositions_of("telegram_conversation_state") == ["SANITIZE"]
    assert not TelegramUpdateReplayRow.__table__.foreign_keys
