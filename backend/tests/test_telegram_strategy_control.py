"""Per-coin strategy control from Telegram: phrasings, apply/undo, refusals, owner-only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db.base import Base
from app.db.models import (
    AuditLog,
    Membership,
    Organization,
    StrategyLifecycleEvent,
    User,
    UserStrategy,
    UserStrategyVersion,
)
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.autonomous_trading_settings import AutonomousTradingSettingsUpdate
from app.schemas.common import MembershipRole, StrategyId, StrategyLifecycleState
from app.schemas.strategy_library import StrategyCard
from app.services.audit_service import AuditService
from app.services.autonomous_trading_settings_service import AutonomousTradingSettingsService
from app.telegram_trade_instructions.strategy_control import (
    OPEN_TRADES_LINE,
    StrategyControl,
    StrategyControlInbound,
    load_snapshot,
    parse_undo_callback,
    undo_callback_data,
)
from app.telegram_trade_instructions.strategy_intent import (
    StrategyChange,
    StrategyRefusal,
    StrategyStatus,
    change_from_args,
    might_claim,
    parse,
)

KNOWN = {"BTC", "ETH", "SOL", "ZEC", "HYPE"}
ORG = uuid.UUID("00000000-0000-0000-0000-00000000a001")
OWNER = uuid.UUID("00000000-0000-0000-0000-00000000a002")
TRADER = uuid.UUID("00000000-0000-0000-0000-00000000a003")
KIND = {
    "d_line": "d_line/v2",
    "nested": "operational_nested_continuation/v1",
    "sfp": "swing_failure_pattern/v1",
}


# -- phrasings (pure) -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("turn off Nested on HYPE", StrategyChange("off", ("HYPE",), ("nested",))),
        ("Turn Nested off for HYPE.", StrategyChange("off", ("HYPE",), ("nested",))),
        ("disable nested continuation on hypeusdt", StrategyChange("off", ("HYPE",), ("nested",))),
        ("stop SFP on ETH", StrategyChange("off", ("ETH",), ("sfp",))),
        ("use D-line on SOL", StrategyChange("on", ("SOL",), ("d_line",))),
        ("turn on dline for sol", StrategyChange("on", ("SOL",), ("d_line",))),
        ("enable d line on SOL-USDT", StrategyChange("on", ("SOL",), ("d_line",))),
        ("only D-line on BTC", StrategyChange("only", ("BTC",), ("d_line",))),
        ("use only D-line on BTC", StrategyChange("only", ("BTC",), ("d_line",))),
        ("just dline and sfp for BTC", StrategyChange("only", ("BTC",), ("d_line", "sfp"))),
        ("pause the bot on ZEC", StrategyChange("pause", ("ZEC",))),
        ("pause ZEC", StrategyChange("pause", ("ZEC",))),
        ("stop trading on ZEC and SOL", StrategyChange("pause", ("ZEC", "SOL"))),
        ("resume ZEC", StrategyChange("resume", ("ZEC",))),
        ("/resume the bot on zec", StrategyChange("resume", ("ZEC",))),
        ("turn off nested on DOGE", StrategyChange("off", ("DOGE",), ("nested",))),
        ("which strategies run on ETH?", StrategyStatus(("ETH",))),
        ("what's running on SOL?", StrategyStatus(("SOL",))),
        ("strategy status", StrategyStatus()),
        ("show strategies", StrategyStatus()),
        ("turn off Fibonacci on HYPE", StrategyRefusal("unknown_strategy", "fibonacci")),
        ("use Nested 15m on SOL", StrategyRefusal("env_setting")),
        ("change nested timeframes on SOL", StrategyRefusal("env_setting")),
        ("turn off nested shorts on HYPE", StrategyRefusal("direction")),
        ("set risk per trade to 2%", StrategyRefusal("risk_setting")),
        ("turn off the kill switch", StrategyRefusal("risk_setting")),
        ("raise the daily budget", StrategyRefusal("risk_setting")),
        ("turn off nested", StrategyRefusal("needs_coin")),
    ],
)
def test_phrasings(text: str, expected: object) -> None:
    assert parse(text, KNOWN) == expected


@pytest.mark.parametrize(
    "text",
    [
        "should I turn off Nested on HYPE?",  # a question: the chat answers it
        "is Nested any good on HYPE?",
        "what's the price of ETH?",
        "which strategies run on DOGE?",  # status only names known coins
        "long ETH now sl 3120",  # a trade instruction
        "cancel all",
        "list",
        "turn off the lights",
        "turn on the light in the kitchen",  # no known strategy or coin
        "switch on the lights",
        "pause the bot",
        "use a limit order on SOL",
        "turn on notifications for BTC",
        "I think nested is weak on HYPE",
        "pause DOGE",  # unknown coin without "on": not ours
        "only BTC",
    ],
)
def test_near_misses_go_to_chat(text: str) -> None:
    assert parse(text, KNOWN) is None


def test_might_claim_is_a_cheap_first_word_check() -> None:
    assert might_claim("turn off Nested on HYPE") and might_claim("which strategies?")
    assert not might_claim("long ETH now sl 3120") and not might_claim("hello")


def test_typed_tool_args() -> None:
    assert change_from_args({"coin": "hype", "strategy": "nested", "action": "off"}) == (
        StrategyChange("off", ("HYPE",), ("nested",))
    )
    assert change_from_args({"coin": "ZEC", "action": "pause"}) == StrategyChange("pause", ("ZEC",))
    assert change_from_args({"coin": "ZEC", "strategy": "fib", "action": "on"}) == (
        StrategyRefusal("unknown_strategy", "fib")
    )
    assert change_from_args({"coin": "", "action": "pause"}) == StrategyRefusal("needs_coin")
    assert change_from_args({"coin": "ZEC", "action": "on"}) is None
    assert change_from_args({"coin": "ZEC", "action": "delete"}) is None


def test_undo_callback_is_signed_per_organization_and_token() -> None:
    audit = uuid.uuid4()
    data = undo_callback_data(audit, organization_id=ORG, bot_token="t1")
    assert len(data.encode()) <= 64
    assert parse_undo_callback(data, organization_id=ORG, bot_token="t1") == audit
    assert parse_undo_callback(data, organization_id=uuid.uuid4(), bot_token="t1") is None
    assert parse_undo_callback(data, organization_id=ORG, bot_token="t2") is None
    forged = data[:-1] + ("0" if data[-1] != "0" else "1")
    assert parse_undo_callback(forged, organization_id=ORG, bot_token="t1") is None


# -- database -----------------------------------------------------------------------------


def _card(name: str) -> dict[str, object]:
    rule = ["Sample rule."]
    return StrategyCard(
        strategy_name=name,
        entry_conditions=rule,
        confirmation_conditions=rule,
        invalidation=rule,
        stop_loss=rule,
        take_profit_plan=rule,
        runner_plan=rule,
        position_sizing=rule,
        no_trade_rules=rule,
        success_criteria=rule,
    ).model_dump(mode="json")


def _strategy(
    session: Session, family: str, coin: str, *, approved: bool = True, enabled: bool = True
) -> uuid.UUID:
    sid = uuid.uuid4()
    session.add(
        UserStrategy(
            id=sid,
            organization_id=ORG,
            user_id=OWNER,
            name=f"{family} {coin}",
            setup_type=StrategyId.HTF_TREND_PULLBACK,
            enabled=enabled,
            paper_eligible=True,
        )
    )
    session.flush()
    version = uuid.uuid4()
    session.add(
        UserStrategyVersion(
            id=version,
            strategy_id=sid,
            version=1,
            card=_card(f"{family} {coin}"),
            content_hash="c" * 64,
            pattern_spec={"kind": KIND[family], "symbol": f"{coin}USDT", "trigger_timeframe": "1h"},
        )
    )
    session.flush()
    session.add(
        StrategyLifecycleEvent(
            organization_id=ORG,
            strategy_id=sid,
            strategy_version_id=version,
            prior_state=None,
            new_state=StrategyLifecycleState.APPROVED if approved else StrategyLifecycleState.DRAFT,
            evidence_snapshot={},
            occurred_at=datetime(2026, 12, 1, tzinfo=UTC),
            event_hash="e" * 64,
        )
    )
    session.flush()
    return sid


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    w = SimpleNamespace(factory=factory, ids={})
    with factory() as session:
        session.add(Organization(id=ORG, name="Strategy control org"))
        for user, role in ((OWNER, MembershipRole.OWNER), (TRADER, MembershipRole.TRADER)):
            session.add(User(id=user, email=f"{user.hex}@test.example", hashed_password="x"))
            session.flush()
            session.add(Membership(user_id=user, organization_id=ORG, role=role))
        for family, coin in (
            ("d_line", "HYPE"),
            ("nested", "HYPE"),
            ("d_line", "BTC"),
            ("nested", "BTC"),
            ("sfp", "BTC"),
            ("d_line", "ZEC"),
            ("nested", "ZEC"),
        ):
            w.ids[(family, coin)] = _strategy(session, family, coin)
        w.ids[("d_line", "SOL")] = _strategy(session, "d_line", "SOL", enabled=False)
        w.ids[("sfp", "ETH")] = _strategy(session, "sfp", "ETH", approved=False)
        WatcherWatchlistRepository(session).replace(
            ORG,
            [(f"{coin}USDT", True) for coin in ("BTC", "ETH", "SOL", "ZEC", "HYPE")],
            expected_revision=0,
        )
        selected = [
            sid for key, sid in w.ids.items() if key not in {("d_line", "SOL"), ("sfp", "ETH")}
        ]
        AutonomousTradingSettingsService(session, AuditService(session)).update(
            AutonomousTradingSettingsUpdate(strategy_ids=selected, strategy_scope="selected"),
            organization_id=ORG,
            user_id=OWNER,
        )
        session.commit()
    w.control = StrategyControl(factory, organization_id=ORG, user_id=OWNER)
    yield w
    engine.dispose()


def _line(w: SimpleNamespace, coin: str) -> str:
    with w.factory() as session:
        return load_snapshot(session, organization_id=ORG, user_id=OWNER).coin_line(coin)


def _risk(w: SimpleNamespace) -> tuple[object, object, object]:
    with w.factory() as session:
        view = AutonomousTradingSettingsService(session, AuditService(session)).get(
            organization_id=ORG, user_id=OWNER
        )
    return view.risk_per_trade_percent, view.daily_loss_limit_percent, view.max_trades_per_day


def _run(w: SimpleNamespace, text: str, update_id: int = 1):  # type: ignore[no-untyped-def]
    intent = parse(text, w.control.known_coins())
    assert intent is not None, text
    return w.control.run(intent, message=text, update_id=update_id)


def test_turn_off_then_undo(world: SimpleNamespace) -> None:
    risk = _risk(world)
    reply = _run(world, "turn off Nested on HYPE")
    assert reply.text.splitlines()[1] == "HYPE: D-line on · Nested on → D-line on · Nested off"
    assert OPEN_TRADES_LINE in reply.text and reply.audit_id is not None
    with world.factory() as session:
        record = session.get(AuditLog, reply.audit_id)
        assert record.resource_type == "telegram_strategy_control"
        assert record.redacted_metadata["message"] == "turn off Nested on HYPE"
        assert record.redacted_metadata["source"] == "telegram"
        strategy = session.get(UserStrategy, world.ids[("nested", "HYPE")])
        assert strategy.enabled  # unticked on the Bot page, still enabled (alerts keep running)
    assert _risk(world) == risk  # never a risk number
    assert world.control.undo(reply.audit_id).splitlines()[1] == (
        "HYPE: D-line on · Nested off → D-line on · Nested on"
    )
    assert world.control.undo(reply.audit_id) == "Already undone."


def test_only_and_use_enable_a_disabled_strategy(world: SimpleNamespace) -> None:
    reply = _run(world, "only D-line on BTC")
    assert "BTC: D-line on · Nested on · SFP on → D-line on · Nested off · SFP off" in reply.text
    reply = _run(world, "use D-line on SOL", update_id=2)
    assert "SOL: D-line off → D-line on" in reply.text
    with world.factory() as session:
        assert session.get(UserStrategy, world.ids[("d_line", "SOL")]).enabled
    # Undo puts the enable switch back too.
    world.control.undo(reply.audit_id)
    with world.factory() as session:
        assert not session.get(UserStrategy, world.ids[("d_line", "SOL")]).enabled
    assert _line(world, "SOL") == "D-line off"


def test_pause_and_resume_restore_what_ran_before(world: SimpleNamespace) -> None:
    _run(world, "turn off Nested on ZEC", update_id=1)
    reply = _run(world, "pause the bot on ZEC", update_id=2)
    assert "ZEC: D-line on · Nested off → D-line off · Nested off" in reply.text
    reply = _run(world, "resume ZEC", update_id=3)
    assert "ZEC: D-line off · Nested off → D-line on · Nested off" in reply.text


def test_resume_restores_the_pause_even_after_a_later_apply(world: SimpleNamespace) -> None:
    _run(world, "pause ZEC", update_id=1)
    _run(world, "use D-line on ZEC", update_id=2)  # a later apply touches ZEC
    _run(world, "turn off D-line on ZEC", update_id=3)
    for n in range(4, 60):  # far more than any "last N rows" window of org audits
        _run(world, "turn off Nested on HYPE" if n % 2 else "use Nested on HYPE", update_id=n)
    reply = _run(world, "resume ZEC", update_id=100)
    assert "→ D-line on · Nested on" in reply.text


def test_undo_refuses_when_the_coin_is_no_longer_watched(world: SimpleNamespace) -> None:
    reply = _run(world, "pause ZEC", update_id=1)
    with world.factory() as session:
        repo = WatcherWatchlistRepository(session)
        current = repo.load(ORG)
        repo.replace(
            ORG,
            [(f"{c}USDT", True) for c in ("BTC", "ETH", "SOL", "HYPE")],
            expected_revision=current.revision,
        )
        session.commit()
    text = world.control.undo(reply.audit_id)
    assert text.startswith("Not undone: ZEC is no longer on your watchlist")
    assert _line(world, "ZEC") == "D-line off · Nested off"


def test_undo_refuses_after_a_later_change(world: SimpleNamespace) -> None:
    first = _run(world, "turn off Nested on HYPE", update_id=1)
    _run(world, "use Nested on HYPE", update_id=2)
    assert world.control.undo(first.audit_id).startswith("Not undone: these strategies changed")
    assert _line(world, "HYPE") == "D-line on · Nested on"


def test_replay_applies_once(world: SimpleNamespace) -> None:
    assert _run(world, "pause ZEC", update_id=7) is not None
    assert _run(world, "pause ZEC", update_id=7) is None
    with world.factory() as session:
        rows = session.scalars(
            select(AuditLog).where(AuditLog.resource_type == "telegram_strategy_control")
        ).all()
    assert len(rows) == 1


def test_unknown_coin_unwatched_coin_and_missing_family(world: SimpleNamespace) -> None:
    assert (
        "DOGE: not on your watchlist and no strategies"
        in _run(world, "turn off nested on DOGE").text
    )
    with world.factory() as session:
        WatcherWatchlistRepository(session).replace(
            ORG, [("BTCUSDT", True), ("HYPEUSDT", True)], expected_revision=1
        )
        session.commit()
    reply = _run(world, "use D-line on ZEC", update_id=2)
    assert "ZEC: not on your watchlist" in reply.text and "watchlist first" in reply.text
    assert reply.audit_id is None
    reply = _run(world, "use SFP on HYPE", update_id=3)
    assert "HYPE: no SFP strategy yet" in reply.text and reply.audit_id is None
    reply = _run(world, "use SFP on ETH", update_id=4)
    assert reply.audit_id is None


def test_unapproved_strategy_is_not_turned_on(world: SimpleNamespace) -> None:
    reply = _run(world, "use SFP on ETH")
    assert "ETH: SFP not approved" in reply.text and reply.audit_id is None


def test_refusals_change_nothing(world: SimpleNamespace) -> None:
    for text in ("set risk per trade to 3%", "use Nested 15m on SOL", "turn off fib on HYPE"):
        reply = world.control.run(parse(text, KNOWN), message=text, update_id=9)  # type: ignore[arg-type]
        assert reply is not None and reply.audit_id is None
    assert (
        "can't be changed from Telegram"
        in world.control.run(StrategyRefusal("risk_setting"), message="x").text
    )  # type: ignore[union-attr]
    assert (
        "GOVERNED_DEMO_NESTED_TIMEFRAMES"
        in world.control.run(StrategyRefusal("env_setting"), message="x").text
    )  # type: ignore[union-attr]


def test_owner_only(world: SimpleNamespace) -> None:
    trader = StrategyControl(world.factory, organization_id=ORG, user_id=TRADER)
    reply = trader.run(StrategyChange("pause", ("ZEC",)), message="pause ZEC", update_id=1)
    assert reply.text == "Only the organization owner can change strategies."  # type: ignore[union-attr]
    assert _line(world, "ZEC") == "D-line on · Nested on"


def test_all_eligible_scope_switches_to_a_list(world: SimpleNamespace) -> None:
    with world.factory() as session:
        AutonomousTradingSettingsService(session, AuditService(session)).update(
            AutonomousTradingSettingsUpdate(strategy_scope="all_eligible"),
            organization_id=ORG,
            user_id=OWNER,
        )
        session.commit()
    reply = _run(world, "turn off Nested on BTC")
    assert "BTC: D-line on · Nested on · SFP on → D-line on · Nested off · SFP on" in reply.text
    assert "Switched from “every approved strategy” to a ticked list" in reply.text
    assert "BTC Nested can be off; new strategies won't auto-run until you choose." in reply.text
    assert _line(world, "HYPE") == "D-line on · Nested on"
    world.control.undo(reply.audit_id)
    with world.factory() as session:
        snap = load_snapshot(session, organization_id=ORG, user_id=OWNER)
    assert (
        snap.scope == "all_eligible" and snap.coin_line("BTC") == "D-line on · Nested on · SFP on"
    )


def test_claims_message_checks_the_bound_sender_before_any_db_work(
    world: SimpleNamespace,
) -> None:
    settings = Settings(_env_file=None, environment="local", telegram_bot_token="123:abc")  # type: ignore[call-arg]
    calls: list[int] = []

    class _Counting:
        def known_coins(self) -> frozenset[str]:
            calls.append(1)
            return world.control.known_coins()

    inbound = StrategyControlInbound(
        settings,
        _Counting(),
        _Replier(),
        organization_id=ORG,
        chat_id="55",  # type: ignore[arg-type]
    )
    assert not inbound.claims_message("pause ZEC", chat_id="55", sender_id="66")
    assert not inbound.claims_message("pause ZEC", chat_id="77", sender_id="55")
    assert not calls
    assert inbound.claims_message("pause ZEC", chat_id="55", sender_id="55") and calls


def test_status(world: SimpleNamespace) -> None:
    text = world.control.run(StrategyStatus(("BTC", "SOL")), message="x").text  # type: ignore[union-attr]
    assert "BTC: D-line on · Nested on · SFP on" in text and "SOL: D-line off" in text
    assert "Server timeframes" in text


class _Replier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict | None]] = []
        self.answers: list[str] = []

    def send(self, *, text: str, keyboard: dict | None = None) -> bool:
        self.sent.append((text, keyboard))
        return True

    def answer_callback(self, *, callback_query_id: str, text: str) -> None:
        self.answers.append(text)


def test_inbound_hook_replies_with_a_signed_undo_button(world: SimpleNamespace) -> None:
    settings = Settings(_env_file=None, environment="local", telegram_bot_token="123:abc")  # type: ignore[call-arg]
    replier = _Replier()
    inbound = StrategyControlInbound(settings, world.control, replier, organization_id=ORG)
    assert not inbound.claims_message("should I pause ZEC?")
    assert not inbound.claims_message("turn on the light in the kitchen")
    assert not inbound.claims_message("switch on the lights")
    assert inbound.claims_message("pause ZEC")
    inbound.handle_message(update_id=11, text="pause ZEC")
    text, keyboard = replier.sent[-1]
    assert text.startswith("✅ Strategies changed") and keyboard is not None
    data = keyboard["inline_keyboard"][0][0]["callback_data"]
    assert inbound.is_callback(data)
    head, mac = data.rsplit(":", 1)
    forged = f"{head}:{'0' * 16 if mac != '0' * 16 else '1' * 16}"
    inbound.handle_callback(message_id="1", callback_query_id="cb", data=forged)
    assert replier.answers[-1] == "Not found."
    inbound.handle_callback(message_id="1", callback_query_id="cb", data=data)
    assert replier.answers[-1] == "Undone." and replier.sent[-1][0].startswith("↩️ Undone")
    assert _line(world, "ZEC") == "D-line on · Nested on"


class _FakeControl:
    """Stands in for ``StrategyControlInbound`` at the controller."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.callbacks: list[str] = []

    is_callback = staticmethod(StrategyControlInbound.is_callback)

    @staticmethod
    def claims_message(text: str, **_sender: object) -> bool:
        return parse(text, KNOWN) is not None

    def handle_message(self, *, update_id: int, text: str) -> None:
        self.messages.append(text)

    def handle_callback(self, *, message_id: str | None, callback_query_id: str, data: str) -> None:
        self.callbacks.append(data)


def test_controller_routes_commands_and_leaves_questions_to_the_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.telegram_paper_agent.errors import PaperTelegramTenantError
    from tests.test_telegram_paper_activation import _world
    from tests.test_telegram_trade_instructions_routing import _callback, _message

    undo = undo_callback_data(uuid.uuid4(), organization_id=ORG, bot_token="t")
    world = _world(
        updates=(
            _message(41, "turn off Nested on HYPE"),
            _message(42, "should I turn off Nested on HYPE?"),
            _message(43, "pause ZEC", chat="999"),
            _callback(44, undo),
        )
    )
    control = _FakeControl()
    world.controller._strategy_control = control  # type: ignore[assignment]
    world.controller.arm()
    agent_calls: list[str] = []

    def _agent_message(**kwargs: object) -> None:
        agent_calls.append(str(kwargs.get("text")))
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    world.controller.poll_once()
    assert control.messages == ["turn off Nested on HYPE"]
    assert control.callbacks == [undo]
    assert agent_calls == ["should I turn off Nested on HYPE?"]
