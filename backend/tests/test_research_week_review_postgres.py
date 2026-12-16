"""Research -> Week review on PostgreSQL: the week's trade query (venue evidence, sources) and
the one-row-per-week note upsert."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes import research_week_review as routes
from app.db.models import JournalTrade, Organization, User
from app.db.research_week_review import ResearchWeekNoteRow
from app.schemas.common import JournalTradeSource, JournalTradeStatus, TradeDirection
from app.services.day_review_sim import Candle
from app.services.week_review import compute_week, load_week_trades

ORG = uuid.UUID("7d1a2b3c-4e5f-4061-8a7b-9c0d1e2f3a4b")
OTHER = uuid.UUID("8e2b3c4d-5f60-4172-9b8c-0d1e2f3a4b5c")
USER = uuid.UUID("9f3c4d5e-6071-4283-8c9d-1e2f3a4b5c6d")
WEEK = date(2026, 12, 7)
MONDAY = datetime(2026, 12, 7, tzinfo=UTC)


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
        pytest.skip("PostgreSQL is unavailable for the Week review test.")
    try:
        made = sessionmaker(bind=engine, expire_on_commit=False)
        with made() as session:
            session.add(Organization(id=ORG, name="Week review bot"))
            session.add(Organization(id=OTHER, name="Week review other"))
            session.add(User(id=USER, email="week-review@test.example", hashed_password="x"))
            session.commit()
        yield made
    finally:
        drop_clone(engine)


def _trade(session: Session, **over: object) -> JournalTrade:
    values: dict[str, object] = {
        "organization_id": ORG,
        "user_id": USER,
        "source": JournalTradeSource.PAPER_EXECUTION,
        "execution_lifecycle_id": uuid.uuid4(),
        "exchange": "BLOFIN_DEMO",
        "status": JournalTradeStatus.CLOSED,
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "direction": TradeDirection.LONG,
        "strategy_label": "Nested BTCUSDT long 15m",
        "entry_price": Decimal("100"),
        "entry_time": MONDAY + timedelta(days=1, hours=10),
        "planned_stop_price": Decimal("98"),
        "planned_targets": [{"price": "103", "size_fraction": "0.5", "label": "TP1"}],
        "exit_price": Decimal("98"),
        "exit_time": MONDAY + timedelta(days=1, hours=10, minutes=12),
        "net_pnl": Decimal("-10"),
        "planned_risk_amount": Decimal("10"),
    }
    values.update(over)
    trade = JournalTrade(**values)
    session.add(trade)
    session.flush()
    return trade


def test_the_week_query_keeps_demo_bot_trades_and_leaves_everything_else_out(
    factory: sessionmaker[Session],
) -> None:
    with factory() as session:
        kept = _trade(session)
        _trade(session, exchange=None)  # a paper-execution row with no BloFin demo evidence
        _trade(session, organization_id=OTHER)
        _trade(session, source=JournalTradeSource.BLOFIN_LIVE_MANUAL, execution_lifecycle_id=None)
        _trade(session, entry_time=MONDAY - timedelta(hours=1))  # Sunday night: last week
        _trade(session, entry_time=MONDAY + timedelta(days=7))  # next Monday 00:00
        hand = _trade(
            session,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            execution_lifecycle_id=None,
            entry_time=MONDAY + timedelta(days=3),
        )
        session.commit()
        rows, truncated = load_week_trades(
            session, organization_id=ORG, week_start=WEEK, include_hand=False
        )
        assert [r.id for r in rows] == [kept.id] and truncated is False
        both, _ = load_week_trades(session, organization_id=ORG, week_start=WEEK, include_hand=True)
        assert [r.id for r in both] == [kept.id, hand.id]


def test_compute_week_on_postgres_reads_each_coins_candles_once(
    factory: sessionmaker[Session],
) -> None:
    calls: list[str] = []

    def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        calls.append(symbol)
        step = timedelta(minutes=5)
        out, t = [], start
        while t + step <= end:
            out.append(
                Candle(t, t + step, Decimal(100), Decimal("100.4"), Decimal("99.6"), Decimal(100))
            )
            t += step
        return out

    with factory() as session:
        _trade(session)
        _trade(
            session,
            entry_time=MONDAY + timedelta(days=1, hours=14),
            exit_time=MONDAY + timedelta(days=1, hours=14, minutes=30),
        )
        session.commit()
        payload = compute_week(
            session,
            organization_id=ORG,
            week_start=WEEK,
            include_hand=False,
            now=MONDAY + timedelta(days=6),
            read_candles=read,
        )
    assert len(payload["trades"]) == 2 and payload["summary"]["trades"] == 2
    assert all(t["what_if"]["status"] == "ok" for t in payload["trades"])
    assert calls == ["BTCUSDT"]  # the two windows of one coin merge into one read


def test_note_upsert_keeps_one_row_per_week_and_the_unique_key_holds(
    factory: sessionmaker[Session],
) -> None:
    def values(text: str, org: uuid.UUID = ORG) -> dict[str, object]:
        now = datetime.now(UTC)
        return {
            "organization_id": org,
            "user_id": USER,
            "week_start": WEEK,
            "text": text,
            "created_at": now,
            "updated_at": now,
        }

    with factory() as session:
        routes._upsert_note(session, values("first"))
        session.commit()
        routes._upsert_note(session, values("second"))
        routes._upsert_note(session, values("other org", OTHER))
        session.commit()
        notes = {n.organization_id: n.text for n in session.scalars(select(ResearchWeekNoteRow))}
        assert notes == {ORG: "second", OTHER: "other org"}
    with factory() as session:
        session.add(
            ResearchWeekNoteRow(organization_id=ORG, user_id=USER, week_start=WEEK, text="dup")
        )
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()
        assert session.scalar(select(func.count()).select_from(ResearchWeekNoteRow)) == 2
