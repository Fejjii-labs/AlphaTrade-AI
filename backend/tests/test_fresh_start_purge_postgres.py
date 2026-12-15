"""scripts/fresh_start_purge.py against a disposable PostgreSQL (the test seam).

``purge_transaction`` is the same code path ``--execute`` runs on staging, minus the
host guard. Every test seeds a fresh full schema, runs the real reset, then reads
the result with the code that enforces it.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    AccountRiskAccountingState,
    AccountSafetyEpoch,
    AuditLog,
    BloFinDemoSyncSnapshot,
    BotRiskSettings,
    DailyRiskState,
    ExecutionAccount,
    Organization,
    Position,
    User,
)
from app.db.risk_policy import RiskPolicyBreakerInterval, RiskPolicyBreakerState
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.db.telegram_paper_agent import TelegramPaperNotificationRow
from app.db.telegram_security import TelegramOutboxRow
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.persistence.telegram_postgres import PostgresTelegramSecurityStore
from app.schemas.common import AuditEventType, PositionStatus, TradeDirection
from app.services.demo_risk_v2 import demo_v2_claim_refusal
from app.services.risk_policy.equity_stop import evaluate_equity_stop
from tests.support.postgres_persistence import phase7_plan_session_factory, requires_postgres

pytestmark = requires_postgres

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fresh_start_purge.py"
_spec = importlib.util.spec_from_file_location("fresh_start_purge_pg", SCRIPT)
assert _spec and _spec.loader
purge = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = purge  # dataclasses resolve annotations through it
_spec.loader.exec_module(purge)


def _today() -> date:
    return datetime.now(UTC).date()


class World:
    def __init__(self) -> None:
        self.factory: sessionmaker[Session] = phase7_plan_session_factory()
        bind = self.factory.kw["bind"]
        assert isinstance(bind, Engine)
        self.engine = bind
        self.org = uuid4()
        self.user = uuid4()
        self.account = uuid4()
        with self.factory() as session:
            self.add_tenant(session, self.org, self.user, self.account, guest=False)
            session.commit()

    @staticmethod
    def add_tenant(session: Session, org: UUID, user: UUID, account: UUID, *, guest: bool) -> None:
        session.add(Organization(id=org, name=f"org {org}", is_guest_sandbox=guest))
        session.add(User(id=user, email=f"{user}@example.com", hashed_password="x"))
        session.flush()
        session.add(ExecutionAccount(id=account, organization_id=org, user_id=user, name="demo"))
        session.flush()

    def purge(self, **options: Any) -> tuple[Any, list[str]]:
        lines: list[str] = []
        with self.engine.connect() as conn:
            outcome = purge.purge_transaction(
                conn, purge.PurgeOptions(execute=True, **options), out=lines.append
            )
        return outcome, lines

    def dry_run(self) -> tuple[Any, list[str]]:
        lines: list[str] = []
        with self.engine.connect() as conn:
            outcome = purge.purge_transaction(conn, purge.PurgeOptions(), out=lines.append)
        return outcome, lines

    def count(self, table: str) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one())


@pytest.fixture
def world() -> World:
    return World()


def _ledger(world: World, **fields: Any) -> None:
    values: dict[str, Any] = {
        "organization_id": world.org,
        "account_id": world.account,
        "max_notional": Decimal("10000"),
        "max_daily_loss": Decimal("100"),
        "max_trade_slots": 10,
        "max_symbol_notional": Decimal("5000"),
    }
    values.update(fields)
    with world.factory() as session:
        session.add(AccountRiskAccountingState(**values))
        session.add(AccountSafetyEpoch(organization_id=world.org, account_id=world.account))
        session.add(
            BotRiskSettings(
                id=1,
                risk_per_trade_pct=Decimal("2"),
                daily_stop_pct=Decimal("3"),
                leverage=5,
                margin_mode="isolated",
            )
        )
        session.commit()


def _plan(risk: str) -> Any:
    """The fields ``demo_v2_claim_refusal`` reads from a TradePlanRevision."""

    return SimpleNamespace(
        risk_and_exits=SimpleNamespace(
            margin_assumption_version="2",
            leverage=5,
            risk_budget=SimpleNamespace(value=Decimal(risk)),
        ),
        margin_mode=SimpleNamespace(value="ISOLATED"),
        calculation_inputs=[],
    )


def _carried(world: World) -> AccountRiskAccountingState:
    with world.factory() as session:
        row = session.query(AccountRiskAccountingState).one()
        session.expunge(row)
        return row


# ---------------------------------------------------------------- part 1: risk carry-over


def test_same_day_demo_loss_survives_the_purge_and_still_blocks_the_next_trade(
    world: World,
) -> None:
    today = _today()
    _ledger(
        world,
        actual_daily_loss=Decimal("25"),
        demo_loss_utc_date=today,
        reserved_notional=Decimal("400"),
        reserved_daily_loss=Decimal("10"),
        reserved_trade_slots=1,
        demo_reserved_daily_loss=Decimal("10"),
        symbol_reserved={"ETH-USDT": "400"},
        demo_equity_baseline=Decimal("1000"),
        demo_equity_baseline_date=today,
        demo_equity_last=Decimal("975"),
        demo_equity_last_at=datetime.now(UTC),
        actual_trade_count=3,
        trade_slot_business_date=today,
    )
    outcome, lines = world.purge()
    assert outcome.code == 0, lines

    row = _carried(world)
    # Today's realised loss, baseline and slot count are carried; wiped reservations freed.
    assert row.actual_daily_loss == Decimal("25") and row.demo_loss_utc_date == today
    assert row.demo_equity_baseline == Decimal("1000")
    assert row.demo_equity_baseline_date == today
    assert row.actual_trade_count == 3
    assert (row.reserved_notional, row.reserved_daily_loss, row.reserved_trade_slots) == (0, 0, 0)
    assert row.demo_reserved_daily_loss == 0 and row.symbol_reserved == {}
    assert world.count("account_safety_epochs") == 1

    # The enforcing gate reads the carried row: 25 lost + 10 risk > 3% of 1000.
    with world.factory() as session:
        accounting = session.get(AccountRiskAccountingState, row.id)
        assert accounting is not None
        refusal = demo_v2_claim_refusal(session, accounting, _plan("10"), Decimal("1000"))
        assert refusal == "insufficient_daily_loss_allocation"
        # A trade that still fits the remaining allowance is allowed (limited, not frozen).
        assert demo_v2_claim_refusal(session, accounting, _plan("4"), Decimal("1000")) is None

    # The equity stop keeps today's baseline: a 10% drop from it still trips, instead of
    # the purge's "first sight" seeding a new baseline at the lower equity.
    verdict = evaluate_equity_stop(
        threshold_percent=Decimal("10"),
        grace=timedelta(minutes=5),
        baseline=row.demo_equity_baseline,
        baseline_day=row.demo_equity_baseline_date,
        first_sight=row.demo_equity_baseline_date is None,
        trip_at_threshold=True,
        equity=Decimal("900"),
        now=datetime.now(UTC),
    )
    assert verdict.trip is True


def test_without_the_carry_the_same_trade_would_have_been_allowed(world: World) -> None:
    """Control for the test above: a fresh ledger row has the whole allowance."""

    _ledger(world)
    with world.factory() as session:
        accounting = session.query(AccountRiskAccountingState).one()
        assert demo_v2_claim_refusal(session, accounting, _plan("10"), Decimal("1000")) is None


def test_open_position_override_keeps_exposure_charged(world: World) -> None:
    _ledger(
        world,
        actual_notional=Decimal("700"),
        symbol_actual={"BTC-USDT": "700"},
    )
    with world.factory() as session:
        session.add(
            Position(
                organization_id=world.org,
                user_id=world.user,
                symbol="BTC-USDT",
                direction=TradeDirection.LONG,
                size=Decimal("1"),
                entry_price=Decimal("100"),
                leverage=Decimal("1"),
                status=PositionStatus.OPEN,
                opened_at=datetime.now(UTC),
            )
        )
        session.commit()
    refused, _ = world.purge()
    assert refused.code == 2
    outcome, lines = world.purge(allow_open_positions=True)
    assert outcome.code == 0, lines
    assert _carried(world).actual_notional == Decimal("700")
    assert any("exposure charged" in line for line in lines)


def test_no_loss_day_purges_cleanly(world: World) -> None:
    _ledger(world, demo_loss_utc_date=_today())
    with world.factory() as session:
        session.add(
            DailyRiskState(
                organization_id=world.org,
                user_id=world.user,
                day=_today(),
                realized_pnl=Decimal("12.5"),
            )
        )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines
    assert world.count("daily_risk_states") == 0
    assert world.count("account_risk_accounting_states") == 1


@pytest.mark.parametrize(
    "seed",
    ["daily_loss", "daily_lock", "breaker_tripped", "breaker_drop", "breaker_open_window"],
)
def test_same_day_paper_loss_refuses_unless_the_flag_is_given(world: World, seed: str) -> None:
    today = _today()
    now = datetime.now(UTC)
    with world.factory() as session:
        if seed in {"daily_loss", "daily_lock"}:
            session.add(
                DailyRiskState(
                    organization_id=world.org,
                    user_id=world.user,
                    day=today,
                    realized_pnl=Decimal("-40") if seed == "daily_loss" else Decimal("0"),
                    locked=seed == "daily_lock",
                )
            )
        elif seed == "breaker_open_window":
            session.add(
                RiskPolicyBreakerInterval(
                    organization_id=world.org,
                    account_id=world.account,
                    kind="daily",
                    phase="open",
                    occurred_at=now - timedelta(hours=1),
                )
            )
        else:
            session.add(
                RiskPolicyBreakerState(
                    organization_id=world.org,
                    account_id=world.account,
                    equity_peak=Decimal("10000"),
                    day_start_equity=Decimal("10000"),
                    day_start_on=today,
                    last_equity=Decimal("9500") if seed == "breaker_drop" else Decimal("10000"),
                    equity_stop_tripped_on=today if seed == "breaker_tripped" else None,
                    updated_at=now,
                )
            )
        session.commit()

    _, dry_lines = world.dry_run()
    assert any(line.startswith("same-day risk state not carried:") for line in dry_lines)

    refused, lines = world.purge()
    assert refused.code == 2
    assert any("--allow-same-day-risk-reset" in line for line in lines)
    assert sum(refused.guards["same_day_risk"].values()) == 1
    # Refused means rolled back: the state is still there.
    table = {
        "daily_loss": "daily_risk_states",
        "daily_lock": "daily_risk_states",
        "breaker_open_window": "risk_policy_breaker_intervals",
    }.get(seed, "risk_policy_breaker_states")
    assert world.count(table) == 1

    outcome, lines = world.purge(allow_same_day_risk_reset=True)
    assert outcome.code == 0, lines
    assert purge.SAME_DAY_RESET_BANNER in lines
    assert world.count(table) == 0


def test_a_closed_breaker_window_and_yesterdays_loss_do_not_refuse(world: World) -> None:
    now = datetime.now(UTC)
    with world.factory() as session:
        session.add(
            DailyRiskState(
                organization_id=world.org,
                user_id=world.user,
                day=_today() - timedelta(days=3),
                realized_pnl=Decimal("-40"),
                locked=True,
            )
        )
        for phase, at in (("open", now - timedelta(hours=5)), ("close", now - timedelta(hours=2))):
            session.add(
                RiskPolicyBreakerInterval(
                    organization_id=world.org,
                    account_id=world.account,
                    kind="daily",
                    phase=phase,
                    occurred_at=at,
                )
            )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines


def test_guest_sandbox_losses_never_block(world: World) -> None:
    org, user, account = uuid4(), uuid4(), uuid4()
    with world.factory() as session:
        World.add_tenant(session, org, user, account, guest=True)
        session.add(
            DailyRiskState(
                organization_id=org, user_id=user, day=_today(), realized_pnl=Decimal("-99")
            )
        )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines


# ---------------------------------------------------------------- part 2: processes, queues


def _runtime_row(world: World, component: str, **fields: Any) -> None:
    with world.factory() as session:
        session.add(ControlledRuntimeStatusRow(component=component, **fields))
        session.commit()


@pytest.mark.parametrize(
    ("component", "fields"),
    [
        ("paper_worker", {"heartbeat_at": "fresh"}),
        ("watcher", {"heartbeat_at": "fresh"}),
        # A stale heartbeat but an unexpired Telegram runtime lease: still live.
        ("telegram", {"heartbeat_at": "stale", "lease_expires_at": "future"}),
    ],
)
def test_a_live_worker_or_runtime_refuses_the_purge(
    world: World, component: str, fields: dict[str, str]
) -> None:
    now = datetime.now(UTC)
    values = {
        "fresh": now,
        "stale": now - timedelta(minutes=10),
        "future": now + timedelta(seconds=30),
    }
    _runtime_row(world, component, **{k: values[v] for k, v in fields.items()})
    _, dry_lines = world.dry_run()
    assert any(line.startswith("running processes") for line in dry_lines)
    refused, lines = world.purge()
    assert refused.code == 2
    assert any("--allow-running-processes" in line for line in lines)
    outcome, lines = world.purge(allow_running_processes=True)
    assert outcome.code == 0, lines
    assert purge.RUNNING_PROCESSES_BANNER in lines


def test_stale_heartbeats_and_expired_leases_do_not_refuse(world: World) -> None:
    old = datetime.now(UTC) - timedelta(minutes=10)
    _runtime_row(world, "paper_worker", heartbeat_at=old)
    _runtime_row(world, "telegram", heartbeat_at=old, lease_expires_at=old)
    # API alert cooldown rows are not liveness.
    _runtime_row(world, "paper_worker_alert", heartbeat_at=datetime.now(UTC))
    outcome, lines = world.purge()
    assert outcome.code == 0, lines


def test_another_session_of_the_role_refuses(world: World) -> None:
    """The API has no heartbeat: its open pool connection is the signal."""

    with world.engine.connect() as api_pool:
        api_pool.execute(text("SELECT 1"))
        refused, _ = world.purge()
        assert refused.code == 2
        assert refused.guards["running_processes"][purge.OTHER_SESSIONS_LABEL] >= 1


def test_outbound_queues_are_emptied_in_the_same_transaction(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    with world.factory() as session:
        session.add(
            TelegramOutboxRow(
                outbox_id=uuid4(),
                organization_id=world.org,
                user_id=world.user,
                bot_id="bot",
                chat_id="42",
                idempotency_key="notify:old-trade",
                kind="NOTIFY",
                text="Your ETH trade closed at a loss.",
                state="PENDING",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            TelegramPaperNotificationRow(
                intent_id=uuid4(),
                identity_hash="a" * 64,
                organization_id=world.org,
                user_id=world.user,
                account_id=world.account,
                kind="JOURNAL_OUTCOME",
                resource_type="journal_trade",
                resource_id=uuid4(),
                content_hash="b" * 64,
                telegram_revision_id=uuid4(),
                text="Your ETH trade closed at a loss.",
                created_at=now,
            )
        )
        session.commit()

    # A failed verification rolls back everything: the alert is not wiped on its own.
    monkeypatch.setattr(purge, "count_errors", lambda *a, **k: ["forced failure"])
    failed, _ = world.purge()
    assert failed.code == 3
    assert world.count("telegram_security_outbox") == 1
    monkeypatch.undo()

    outcome, lines = world.purge()
    assert outcome.code == 0, lines
    for table in purge.OUTBOUND_QUEUE_TABLES:
        assert world.count(table) == 0
    # The delivery worker's own claim query finds nothing left to send.
    store = PostgresTelegramSecurityStore(world.factory)
    claimed = store.claim_outbox_batch(
        now=now, limit=10, lease_owner="test", lease_for=timedelta(seconds=30)
    )
    assert claimed == []


# ---------------------------------------------------------------- part 2: resting orders


def _snapshot(world: World, *, positions: int, at: datetime) -> None:
    with world.factory() as session:
        session.add(
            BloFinDemoSyncSnapshot(
                organization_id=world.org,
                user_id=world.user,
                synced_at=at,
                exchange_mode="paper_exchange_demo",
                position_count=positions,
            )
        )
        session.commit()


def test_latest_demo_snapshot_with_a_position_refuses(world: World) -> None:
    now = datetime.now(UTC)
    _snapshot(world, positions=0, at=now - timedelta(hours=1))
    _snapshot(world, positions=1, at=now)
    refused, lines = world.purge()
    assert refused.code == 2
    assert refused.guards["resting_venue_orders"]["blofin_demo_sync_snapshots"] == 1
    assert any("--allow-resting-venue-orders" in line for line in lines)
    outcome, lines = world.purge(allow_resting_venue_orders=True)
    assert outcome.code == 0, lines


def test_an_older_snapshot_with_a_position_does_not_refuse(world: World) -> None:
    now = datetime.now(UTC)
    _snapshot(world, positions=2, at=now - timedelta(hours=1))
    _snapshot(world, positions=0, at=now)
    outcome, lines = world.purge()
    assert outcome.code == 0, lines


def test_an_armed_venue_trigger_refuses(world: World) -> None:
    now = datetime.now(UTC)
    with world.factory() as session:
        session.add(
            TelegramTradeInstructionRow(
                organization_id=world.org,
                user_id=world.user,
                bot_id="bot",
                telegram_update_id=7,
                received_at=now,
                raw_text="long ETH @3180 sl 3120",
                parser="grammar",
                outcome="instruction",
                state="armed",
                venue_algo_id="algo-1",
                latency_ms={},
            )
        )
        session.commit()
    refused, _ = world.purge()
    assert refused.code == 2
    assert refused.guards["resting_venue_orders"]["telegram_trade_instructions"] == 1


# ---------------------------------------------------------------- part 3: references

_FK_COLUMNS_SQL = """
SELECT c.relname, p.relname,
  array(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY u(n, i)
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n ORDER BY u.i),
  array(SELECT a.attname FROM unnest(k.confkey) WITH ORDINALITY u(n, i)
        JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.n ORDER BY u.i)
FROM pg_constraint k
JOIN pg_class c ON c.oid = k.conrelid
JOIN pg_class p ON p.oid = k.confrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE k.contype = 'f' AND n.nspname = 'public'
"""


def _seed_representative_rows(world: World) -> tuple[UUID, UUID]:
    """A trade-shaped graph across PURGE, KEEP and CARRY tables. Returns the ids of the
    purged position and setup that kept rows refer to without a foreign key."""

    now = datetime.now(UTC)
    position_id, setup_id = uuid4(), uuid4()
    _ledger(world, actual_daily_loss=Decimal("5"), demo_loss_utc_date=_today())
    with world.factory() as session:
        session.add(
            Position(
                id=position_id,
                organization_id=world.org,
                user_id=world.user,
                symbol="ETH-USDT",
                direction=TradeDirection.LONG,
                size=Decimal("1"),
                entry_price=Decimal("3000"),
                leverage=Decimal("1"),
                status=PositionStatus.CLOSED,
                opened_at=now - timedelta(hours=2),
                closed_at=now - timedelta(hours=1),
            )
        )
        session.add(
            DailyRiskState(
                organization_id=world.org,
                user_id=world.user,
                day=_today(),
                realized_pnl=Decimal("3"),
            )
        )
        session.add(
            AuditLog(
                organization_id=world.org,
                user_id=world.user,
                actor="worker",
                action=AuditEventType.PAPER_ORDER_CREATED,
                resource_type="position",
                resource_id=str(position_id),
                event_at=now,
            )
        )
        session.add(
            SfpSpotterDecisionRow(
                organization_id=world.org,
                setup_id=setup_id,
                symbol="ETH-USDT",
                direction="long",
                timeframe="15m",
                entry_price=Decimal("3000"),
                stop_price=Decimal("2950"),
                target_price=Decimal("3100"),
                confirmed_at=now,
                alerted_at=now,
            )
        )
        session.add(
            TelegramTradeInstructionRow(
                organization_id=world.org,
                user_id=world.user,
                bot_id="bot",
                telegram_update_id=11,
                received_at=now,
                raw_text="list",
                parser="grammar",
                outcome="list",
                state="answered",
                latency_ms={},
            )
        )
        session.commit()
    return position_id, setup_id


def test_no_kept_row_references_a_purged_id_except_documented_soft_references(
    world: World,
) -> None:
    position_id, setup_id = _seed_representative_rows(world)
    _, dry_lines = world.dry_run()
    reported = [line for line in dry_lines if line.startswith("soft reference kept:")]
    assert len(reported) == len(purge.SOFT_REFERENCES)

    outcome, lines = world.purge()
    assert outcome.code == 0, lines
    with world.engine.connect() as conn:
        orphans: list[str] = []
        for child, parent, child_cols, parent_cols in conn.execute(text(_FK_COLUMNS_SQL)):
            if purge.dispositions_of(child) == ["PURGE"]:
                continue
            match = " AND ".join(
                f'p."{pc}" = c."{cc}"' for cc, pc in zip(child_cols, parent_cols, strict=True)
            )
            present = " AND ".join(f'c."{cc}" IS NOT NULL' for cc in child_cols)
            found = conn.execute(
                text(
                    f'SELECT count(*) FROM "{child}" c WHERE {present} AND NOT EXISTS '
                    f'(SELECT 1 FROM "{parent}" p WHERE {match})'
                )
            ).scalar_one()
            if found:
                orphans.append(f"{child} -> {parent}: {found}")
        assert orphans == []

        # Soft references survive by owner decision and now point at nothing.
        assert conn.execute(text("SELECT count(*) FROM positions")).scalar_one() == 0
        dangling = {
            ("audit_logs", "resource_id"): conn.execute(
                text("SELECT count(*) FROM audit_logs WHERE resource_id = :id"),
                {"id": str(position_id)},
            ).scalar_one(),
            ("sfp_spotter_decisions", "setup_id"): conn.execute(
                text("SELECT count(*) FROM sfp_spotter_decisions WHERE setup_id = :id"),
                {"id": setup_id},
            ).scalar_one(),
        }
    assert dangling == {("audit_logs", "resource_id"): 1, ("sfp_spotter_decisions", "setup_id"): 1}
    documented = {(ref.table, ref.location.split(" ")[0]) for ref in purge.SOFT_REFERENCES}
    assert set(dangling) <= documented
    # Kept and carried tables are intact; purged ones are empty.
    assert world.count("account_risk_accounting_states") == 1
    assert world.count("telegram_trade_instructions") == 0
    assert world.count("daily_risk_states") == 0


# Owner decision (Sofien, 2026-12-15): a fresh start purges the chat threads of open trades
# too. There is no keep-the-active-trade-thread exception, even under the override.
OPEN_TRADE_CHAT_TABLES = (
    "telegram_paper_threads",
    "telegram_paper_messages",
    "telegram_paper_confirmations",
    "telegram_paper_notifications",
)


def test_open_trade_chat_tables_are_purge_with_no_open_trade_exception() -> None:
    for table in OPEN_TRADE_CHAT_TABLES:
        assert table in purge.PURGE_TABLES, table
    assert set(purge.OPEN_POSITION_TABLES) <= set(purge.PURGE_TABLES)
    assert purge.SANITIZE_TABLES.keys() == {"telegram_conversation_state"}


def test_open_trade_threads_and_linked_turns_are_purged_under_the_override(
    world: World,
) -> None:
    from app.db.models import JournalTrade
    from app.db.telegram_conversation import TelegramConversationStateRow
    from app.db.telegram_paper_agent import TelegramPaperMessageRow, TelegramPaperThreadRow
    from app.schemas.common import JournalTradeSource, JournalTradeStatus

    now = datetime.now(UTC)
    trade_id, thread_id = uuid4(), uuid4()
    with world.factory() as session:
        session.add(
            JournalTrade(
                id=trade_id,
                organization_id=world.org,
                user_id=world.user,
                source=JournalTradeSource.MANUAL,
                status=JournalTradeStatus.OPEN,
                symbol="ETH-USDT",
                timeframe="15m",
                direction=TradeDirection.LONG,
            )
        )
        session.flush()
        session.add(
            TelegramPaperThreadRow(
                thread_id=thread_id,
                organization_id=world.org,
                user_id=world.user,
                account_id=world.account,
                binding_id=uuid4(),
                bot_id="bot",
                chat_id="42",
                resource_type="journal_trade",
                resource_id=trade_id,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            TelegramPaperMessageRow(
                message_id=uuid4(),
                thread_id=thread_id,
                organization_id=world.org,
                user_id=world.user,
                role="owner",
                intent="status",
                content="how is my ETH trade?",
                created_at=now,
            )
        )
        linked = {"kind": "journal_trade", "id": str(trade_id)}
        session.add(
            TelegramConversationStateRow(
                organization_id=world.org,
                user_id=world.user,
                bot_id="bot",
                chat_id="42",
                last_update_id=0,
                recent_update_ids=[],
                turns=[
                    {"role": "owner", "text": "open trade", "at": "x", "trade_ids": [linked]},
                    {"role": "owner", "text": "hello", "at": "x", "trade_ids": []},
                ],
            )
        )
        session.commit()

    refused, _ = world.purge()
    assert refused.code == 2  # the open trade still refuses without the override
    assert world.count("telegram_paper_threads") == 1

    outcome, lines = world.purge(allow_open_positions=True)
    assert outcome.code == 0, lines
    for table in ("journal_trades", "telegram_paper_threads", "telegram_paper_messages"):
        assert world.count(table) == 0, table
    with world.factory() as session:
        row = session.query(TelegramConversationStateRow).one()
        assert [turn["text"] for turn in row.turns] == ["hello"]
