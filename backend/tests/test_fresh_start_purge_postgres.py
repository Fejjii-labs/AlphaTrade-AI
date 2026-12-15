"""scripts/fresh_start_purge.py against a disposable PostgreSQL (the test seam).

``purge_transaction`` is the same code path ``--execute`` runs on staging, minus the
host guard. Every test seeds a fresh full schema, runs the real reset, then reads
the result with the code that enforces it.
"""

from __future__ import annotations

import importlib.util
import json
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

    def purge(self, venue: Any = None, **options: Any) -> tuple[Any, list[str]]:
        """``venue``: the fake BloFin demo reader (default: a flat, empty account)."""
        lines: list[str] = []
        with self.engine.connect() as conn:
            outcome = purge.purge_transaction(
                conn,
                purge.PurgeOptions(execute=True, **{"operator": "test-operator", **options}),
                out=lines.append,
                venue_reader=venue or _flat_venue,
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


def _flat_venue() -> Any:
    return purge.VenueState(open_orders=0, algo_orders=0, tpsl_orders=0, positions=0)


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
    # Older than the slowest writer can be while alive (see LIVENESS_WINDOWS).
    old = datetime.now(UTC) - timedelta(seconds=purge.SUPERVISED_LOOP_WINDOW_SECONDS + 60)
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


# ---------------------------------------------------------------- C2: BloFin demo venue


def _venue(**counts: int) -> Any:
    def read() -> Any:
        return purge.VenueState(
            **{"open_orders": 0, "algo_orders": 0, "tpsl_orders": 0, "positions": 0, **counts}
        )

    return read


@pytest.mark.parametrize("kind", ["open_orders", "algo_orders", "tpsl_orders", "positions"])
def test_a_resting_order_or_position_on_blofin_demo_refuses(world: World, kind: str) -> None:
    """The database shows nothing; the venue does."""

    _ledger(world, actual_notional=Decimal("700"), symbol_actual={"BTC-USDT": "700"})
    refused, lines = world.purge(venue=_venue(**{kind: 1}))
    assert refused.code == 2
    assert refused.guards["venue"][kind] == 1
    assert any("BloFin demo" in line and "--allow-resting-venue-orders" in line for line in lines)
    assert world.count("account_risk_accounting_states") == 1

    outcome, lines = world.purge(venue=_venue(**{kind: 1}), allow_resting_venue_orders=True)
    assert outcome.code == 0, lines
    # Venue exposure is still out there: the demo ledger keeps it charged.
    assert _carried(world).actual_notional == Decimal("700")
    assert any("exposure charged" in line for line in lines)


def test_an_unreachable_venue_refuses_even_with_the_order_override(world: World) -> None:
    calls: list[int] = []

    def down() -> Any:
        calls.append(1)
        raise TimeoutError("connect timeout")

    for options in ({}, {"allow_resting_venue_orders": True}, {"allow_running_processes": True}):
        refused, lines = world.purge(venue=down, **options)
        assert refused.code == 2, options
        assert any("could not be queried" in line for line in lines)
        assert any("--skip-venue-check" in line for line in lines)

    calls.clear()
    outcome, lines = world.purge(venue=down, **_SKIP)
    assert outcome.code == 0, lines
    assert calls == [1]  # a skip is only honoured after a read was tried and failed
    assert purge.SKIP_VENUE_CHECK_BANNER in lines


MANUAL_TOKEN = "CHECKED-BLOFIN-DEMO-BY-HAND"  # purge.MANUAL_VENUE_CHECK_TOKEN
_SKIP: dict[str, Any] = {
    "skip_venue_check": True,
    "manual_venue_check": MANUAL_TOKEN,
    "skip_venue_reason": "BloFin demo API 503; demo UI checked by hand: flat, no orders",
}


def _down() -> Any:
    raise ConnectionError("connect refused api-key-abc123")


@pytest.mark.parametrize("venue", [_flat_venue, _venue(algo_orders=1), _venue(positions=2)])
def test_skip_venue_check_refuses_when_the_venue_was_readable(world: World, venue: Any) -> None:
    """Skip is not a bypass: a venue that answered (clear or not) is never skipped."""

    keep_before = world.count("audit_logs")
    for extra in ({}, {"allow_resting_venue_orders": True}):
        refused, lines = world.purge(venue=venue, **_SKIP, **extra)
        assert refused.code == 2, lines
        assert any("--skip-venue-check" in e and "was read" in e for e in refused.errors)
    assert world.count("audit_logs") == keep_before
    assert _receipts(world) == []


def test_skip_venue_check_refuses_when_no_read_was_attempted(world: World) -> None:
    lines: list[str] = []
    with world.engine.connect() as conn:
        outcome = purge.purge_transaction(
            conn,
            purge.PurgeOptions(execute=True, operator="test-operator", **_SKIP),
            out=lines.append,
        )
    assert outcome.code == 2, lines
    assert any("--skip-venue-check" in e and "attempted" in e for e in outcome.errors)


@pytest.mark.parametrize(
    "missing",
    [
        {"manual_venue_check": ""},
        {"manual_venue_check": "yes"},
        {"skip_venue_reason": ""},
        {"skip_venue_reason": "   "},
    ],
)
def test_skip_after_a_failed_read_still_needs_confirmation_and_reason(
    world: World, missing: dict[str, str]
) -> None:
    refused, lines = world.purge(venue=_down, **{**_SKIP, **missing})
    assert refused.code == 2, lines
    assert _receipts(world) == []


def test_a_skip_after_a_failed_read_is_receipted_with_the_failure(world: World) -> None:
    before = datetime.now(UTC)
    outcome, lines = world.purge(venue=_down, **_SKIP)
    assert outcome.code == 0, lines
    (receipt,) = _receipts(world)
    meta = receipt.redacted_metadata
    skip = meta["venue_skip"]
    assert skip["reason"] == _SKIP["skip_venue_reason"]
    assert skip["manual_check_confirmation"] == MANUAL_TOKEN
    assert "ConnectionError" in skip["failed_read_error"]
    assert "abc123" not in json.dumps(meta)
    failed_at = datetime.fromisoformat(skip["failed_read_at"])
    assert before <= failed_at <= datetime.now(UTC)
    assert meta["venue_checked"] is False
    assert meta["operator"] == "test-operator" and meta["os_user"]
    assert "test-operator" in receipt.actor


def test_execute_without_an_operator_refuses(world: World) -> None:
    refused, lines = world.purge(operator="")
    assert refused.code == 2, lines
    assert any("--operator" in e for e in refused.errors)


def test_no_venue_reader_fails_closed(world: World) -> None:
    lines: list[str] = []
    with world.engine.connect() as conn:
        outcome = purge.purge_transaction(conn, purge.PurgeOptions(execute=True), out=lines.append)
    assert outcome.code == 2
    assert any("--skip-venue-check" in line for line in lines)


def test_dry_run_reports_the_venue_state(world: World) -> None:
    lines: list[str] = []
    with world.engine.connect() as conn:
        purge.purge_transaction(
            conn, purge.PurgeOptions(), out=lines.append, venue_reader=_venue(tpsl_orders=2)
        )
    assert any(line.startswith("BloFin demo venue:") and "tpsl_orders=2" in line for line in lines)


# ---------------------------------------------------------------- C3: liveness windows


@pytest.mark.parametrize("age_seconds", [30 * 60, 3 * 3600])
@pytest.mark.parametrize("signal", ["paper_worker", "watcher", "runtime_state", "watcher_beat"])
def test_a_slow_but_alive_writer_still_refuses(world: World, signal: str, age_seconds: int) -> None:
    """Poll intervals go up to 3600 s (x8 failure backoff): an old beat is not a dead one."""

    from app.db.watcher_orchestration import WatcherHeartbeatRow
    from app.db.worker_runtime_state import WorkerRuntimeStateRow

    at = datetime.now(UTC) - timedelta(seconds=age_seconds)
    if signal in {"paper_worker", "watcher"}:
        _runtime_row(world, signal, heartbeat_at=at)
    else:
        with world.factory() as session:
            if signal == "runtime_state":
                session.add(
                    WorkerRuntimeStateRow(component="paper_worker", worker_id="w1", heartbeat_at=at)
                )
            else:
                session.add(
                    WatcherHeartbeatRow(
                        organization_id=world.org,
                        scan_scope="BTC-USDT:15m",
                        owner_id="w1",
                        lease_epoch=1,
                        fencing_token=1,
                        last_beat_at=at,
                    )
                )
            session.commit()
    refused, lines = world.purge()
    assert refused.code == 2, lines
    assert any("--allow-running-processes" in line for line in lines)


def _other_role_url(world: World) -> str:
    from sqlalchemy.engine import make_url

    with world.engine.connect() as conn:
        try:
            conn.execute(text("DROP ROLE IF EXISTS fsp_other_role"))
            conn.execute(text("CREATE ROLE fsp_other_role LOGIN PASSWORD 'fsp-other'"))
            conn.commit()
        except Exception as exc:
            pytest.skip(f"cannot create a second role on the test server: {type(exc).__name__}")
    return (
        make_url(str(world.engine.url.render_as_string(hide_password=False)))
        .set(username="fsp_other_role", password="fsp-other")
        .render_as_string(hide_password=False)
    )


def test_a_session_of_another_role_refuses(world: World) -> None:
    """A pooler or the API logging in as another role is still a live client."""

    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    other = create_engine(_other_role_url(world), poolclass=NullPool)
    try:
        with other.connect() as api_pool:
            api_pool.execute(text("SELECT 1"))
            refused, lines = world.purge()
            assert refused.code == 2, lines
            assert refused.guards["running_processes"][purge.OTHER_SESSIONS_LABEL] >= 1
            # The same check, run by a role that cannot read other roles' details, still
            # counts this session (backend_type is hidden there, the role name is not).
            with other.connect() as limited:
                assert not limited.execute(text(purge.FULL_VISIBILITY_SQL)).scalar_one()
        refused, _ = world.purge()
        assert refused.code == 0
    finally:
        other.dispose()
        with world.engine.connect() as conn:
            conn.execute(text("DROP ROLE IF EXISTS fsp_other_role"))
            conn.commit()


def test_limited_visibility_still_counts_other_roles(world: World) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    other = create_engine(_other_role_url(world), poolclass=NullPool)
    try:
        with world.engine.connect() as owner_session, other.connect() as limited:
            owner_session.execute(text("SELECT 1"))
            assert limited.execute(text(purge.OTHER_SESSIONS_SQL)).scalar_one() >= 1
    finally:
        other.dispose()
        with world.engine.connect() as conn:
            conn.execute(text("DROP ROLE IF EXISTS fsp_other_role"))
            conn.commit()


# ---------------------------------------------------------------- C4: source-row paper loss


@pytest.mark.parametrize("source", ["position", "liquidation", "journal_trade"])
def test_a_paper_loss_missing_from_the_derived_rows_still_refuses(
    world: World, source: str
) -> None:
    """record_after_position_close never ran and no breaker sweep happened: no
    daily_risk_states or breaker row shows the loss. The trade row itself still does."""

    from app.db.models import JournalTrade
    from app.schemas.common import JournalTradeSource, JournalTradeStatus

    now = datetime.now(UTC)
    with world.factory() as session:
        if source == "journal_trade":
            session.add(
                JournalTrade(
                    organization_id=world.org,
                    user_id=world.user,
                    source=JournalTradeSource.PAPER_EXECUTION,
                    status=JournalTradeStatus.CLOSED,
                    symbol="ETH-USDT",
                    timeframe="15m",
                    direction=TradeDirection.LONG,
                    net_pnl=Decimal("-40"),
                    exit_time=now - timedelta(minutes=5),
                )
            )
        else:
            session.add(
                Position(
                    organization_id=world.org,
                    user_id=world.user,
                    symbol="BTC-USDT",
                    direction=TradeDirection.LONG,
                    size=Decimal("1"),
                    entry_price=Decimal("100"),
                    leverage=Decimal("1"),
                    status=PositionStatus.LIQUIDATED
                    if source == "liquidation"
                    else PositionStatus.CLOSED,
                    realized_pnl=Decimal("-40"),
                    opened_at=now - timedelta(hours=1),
                    closed_at=now - timedelta(minutes=5),
                )
            )
        session.commit()
    for derived in purge.SAME_DAY_RISK_CHECKS:
        if derived in {"daily_risk_states", "risk_policy_breaker_states"}:
            assert world.count(derived) == 0

    refused, lines = world.purge()
    assert refused.code == 2, lines
    assert any("--allow-same-day-risk-reset" in line for line in lines)
    table = "journal_trades" if source == "journal_trade" else "positions"
    assert refused.guards["same_day_risk"][f"{table} (closed at a loss)"] == 1

    outcome, lines = world.purge(allow_same_day_risk_reset=True)
    assert outcome.code == 0, lines
    assert purge.SAME_DAY_RESET_BANNER in lines


def test_an_old_loss_or_a_winning_close_today_does_not_refuse(world: World) -> None:
    now = datetime.now(UTC)
    with world.factory() as session:
        for pnl, closed in ((Decimal("-40"), now - timedelta(days=3)), (Decimal("25"), now)):
            session.add(
                Position(
                    organization_id=world.org,
                    user_id=world.user,
                    symbol="BTC-USDT",
                    direction=TradeDirection.LONG,
                    size=Decimal("1"),
                    entry_price=Decimal("100"),
                    leverage=Decimal("1"),
                    status=PositionStatus.CLOSED,
                    realized_pnl=pnl,
                    opened_at=closed - timedelta(hours=1),
                    closed_at=closed,
                )
            )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines


# ---------------------------------------------------------------- C5: override receipts


def _receipts(world: World) -> list[AuditLog]:
    with world.factory() as session:
        rows = (
            session.query(AuditLog)
            .filter(AuditLog.action == AuditEventType.FRESH_START_PURGE_OVERRIDE)
            .all()
        )
        for row in rows:
            session.expunge(row)
        return rows


@pytest.mark.parametrize(
    "flag",
    [
        "allow_open_positions",
        "allow_resting_venue_orders",
        "allow_same_day_risk_reset",
        "allow_running_processes",
        "skip_venue_check",
    ],
)
def test_every_override_leaves_one_audit_receipt_in_the_same_transaction(
    world: World, flag: str
) -> None:
    keep_before = world.count("audit_logs")
    options = _SKIP if flag == "skip_venue_check" else {flag: True}
    outcome, lines = world.purge(venue=_down if flag == "skip_venue_check" else None, **options)
    assert outcome.code == 0, lines
    (receipt,) = _receipts(world)
    assert receipt.redacted_metadata["operator"] == "test-operator"
    assert receipt.redacted_metadata["os_user"]
    assert world.count("audit_logs") == keep_before + 1
    cli = "--" + flag.replace("_", "-")
    assert receipt.redacted_metadata["overrides"] == [cli]
    assert receipt.resource_type == "fresh_start_purge"
    assert set(receipt.redacted_metadata["guards"]) >= {"open_positions", "running_processes"}
    receipt_lines = [line for line in lines if line.startswith("OVERRIDE RECEIPT:")]
    assert len(receipt_lines) == 1
    assert str(receipt.id) in receipt_lines[0] and cli in receipt_lines[0]


def test_no_override_no_receipt(world: World) -> None:
    outcome, lines = world.purge()
    assert outcome.code == 0, lines
    assert _receipts(world) == []
    assert not any(line.startswith("OVERRIDE RECEIPT:") for line in lines)


def test_a_refused_run_with_an_override_leaves_no_receipt(world: World) -> None:
    """The receipt commits with the reset or not at all."""

    refused, lines = world.purge(venue=_venue(positions=1), allow_running_processes=True)
    assert refused.code == 2, lines
    assert _receipts(world) == []
