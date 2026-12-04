"""Day review: dedupe and classification of stored setups, and the worker job (SQLite)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db import models
from app.db.base import Base
from app.db.research_day_review import ResearchDayReviewRow
from app.db.strategy_brain import BrainSetupEventRow, BrainSetupRow
from app.schemas.common import JournalTradeSource, JournalTradeStatus, TradeDirection
from app.services.day_review import (
    LOOKBACK_DAYS,
    compute_review,
    due_days,
    ladder_settings,
    run_day_review_cycle,
    store_review,
)
from app.services.day_review_setups import gate_for, load_day_setups, setup_rows_truncated
from app.services.day_review_sim import Candle

DAY = date(2026, 11, 30)
CONFIRMED_AT = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)


def settings_for(org: uuid.UUID) -> Settings:
    return Settings(
        environment="local",
        database_url="sqlite+pysqlite:///:memory:",
        governed_blofin_demo_organization_id=str(org),
        governed_demo_ladder_families=["nested"],
        governed_demo_ladder_tp1_r="0.75",
        governed_demo_nested_ladder_targets="first_level",
        governed_demo_ladder_breakeven=False,
        governed_demo_ladder_backup_stop=True,
    )


class Reader:
    """Synthetic candles: flat at 100 before the confirmation, then ``after`` per 5 minutes."""

    def __init__(self, *, after: float = 0.0, drop_at: datetime | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.after = after
        self.drop_at = drop_at

    def price(self, t: datetime) -> float:
        if t < CONFIRMED_AT:
            return 100.0
        if self.drop_at is not None and t >= self.drop_at:
            return 97.0
        return 100.0 + self.after * ((t - CONFIRMED_AT) / timedelta(minutes=5))

    def __call__(self, symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        self.calls.append((symbol, interval))
        minutes = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240}[interval]
        step = timedelta(minutes=minutes)
        t = start - (start - datetime(1970, 1, 1, tzinfo=UTC)) % step
        if t < start:
            t += step
        out = []
        while t + step <= end:
            o, c = self.price(t), self.price(t + step - timedelta(minutes=5))
            out.append(
                Candle(
                    t,
                    t + step,
                    Decimal(str(o)),
                    Decimal(str(max(o, c) + 0.2)),
                    Decimal(str(min(o, c) - 0.2)),
                    Decimal(str(c)),
                )
            )
            t += step
        return out


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    w = SimpleNamespace(
        factory=sessionmaker(bind=engine, expire_on_commit=False),
        org=uuid.uuid4(),
        guest=uuid.uuid4(),
        user=uuid.uuid4(),
    )
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic bot org"))
        session.add(models.Organization(id=w.guest, name="Guest", is_guest_sandbox=True))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    yield w
    engine.dispose()


def nested_payload(**over: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "family": "nested_continuation",
        "state": "CONFIRMED",
        "stage": "N2",
        "direction": "long",
        "timeframe": "15m",
        "entry": "100",
        "stop": "98",
        "targets": ["104"],
        "detected_at": CONFIRMED_AT.isoformat(),
        "event_index": 30,
        "anchor_index": 20,
        "impulse_index": 24,
        "pullback_index": 27,
        "confirmed_index": 30,
        "reason_codes": [],
        "risk_state": "not_evaluated",
    }
    payload.update(over)
    return payload


def add_setup(
    session: Session,
    org: uuid.UUID,
    *,
    symbol: str = "BTCUSDT",
    state: str = "BLOCKED_BY_RISK",
    payload: dict[str, Any] | None = None,
    observed_at: datetime = CONFIRMED_AT,
    decision: dict[str, Any] | None = None,
    traded: uuid.UUID | None = None,
) -> uuid.UUID:
    setup_id = uuid.uuid4()
    body = payload or nested_payload()
    session.add(
        BrainSetupRow(
            id=setup_id,
            organization_id=org,
            strategy_id=uuid.uuid4(),
            strategy_version_id=uuid.uuid4(),
            symbol=symbol,
            state=state,
            observed_at=observed_at,
            expires_at=observed_at + timedelta(hours=6),
            payload=body,
            journal_trade_id=traded,
        )
    )
    session.add(
        BrainSetupEventRow(
            id=uuid.uuid4(),
            organization_id=org,
            setup_id=setup_id,
            kind="system_observation",
            occurred_at=observed_at - timedelta(minutes=30),
            payload={**body, "state": "FORMING"},
        )
    )
    if body.get("state") == "CONFIRMED":
        session.add(
            BrainSetupEventRow(
                id=uuid.uuid4(),
                organization_id=org,
                setup_id=setup_id,
                kind="system_observation",
                occurred_at=observed_at,
                payload=body,
            )
        )
    if decision is not None or traded is not None:
        session.add(
            BrainSetupEventRow(
                id=uuid.uuid4(),
                organization_id=org,
                setup_id=setup_id,
                kind="paper_trade_opened" if traded else "paper_decision",
                occurred_at=observed_at + timedelta(seconds=30),
                payload={**body, **(decision or {})},
            )
        )
    session.flush()
    return setup_id


def journal_trade(session: Session, w: SimpleNamespace, **over: Any) -> uuid.UUID:
    trade = models.JournalTrade(
        organization_id=w.org,
        user_id=w.user,
        source=JournalTradeSource.PAPER_EXECUTION,
        status=JournalTradeStatus.CLOSED,
        symbol="BTCUSDT",
        timeframe="15m",
        direction=TradeDirection.LONG,
        entry_price=Decimal("100"),
        exit_price=Decimal("103"),
        planned_stop_price=Decimal("98"),
        entry_time=CONFIRMED_AT,
        exit_time=CONFIRMED_AT + timedelta(hours=2),
        net_pnl=Decimal("12.5"),
        planned_risk_amount=Decimal("10"),
        **over,
    )
    session.add(trade)
    session.flush()
    return trade.id


# --------------------------------------------------------------------------- setups


def test_two_strategy_versions_of_one_setup_dedupe_to_the_most_advanced(
    world: SimpleNamespace,
) -> None:
    with world.factory() as session:
        trade_id = journal_trade(session, world)
        add_setup(session, world.org, decision={"risk_state": "nested_against_4h_trend"})
        traded = add_setup(session, world.org, state="COMPLETED", traded=trade_id)
        setups = load_day_setups(session, organization_id=world.org, day=DAY)
    assert len(setups) == 1
    setup = setups[0]
    assert setup.outcome == "traded"
    assert len(setup.setup_ids) == 2 and traded in setup.setup_ids
    assert setup.journal_trade_id == trade_id
    assert (setup.real_status, setup.real_r) == ("closed", 1.25)  # 12.5 / 10, after fees


def test_different_stage_or_time_are_different_setups(world: SimpleNamespace) -> None:
    with world.factory() as session:
        add_setup(session, world.org)
        add_setup(session, world.org, payload=nested_payload(stage="N3"))
        add_setup(session, world.org, observed_at=CONFIRMED_AT + timedelta(minutes=15))
        assert len(load_day_setups(session, organization_id=world.org, day=DAY)) == 3


def test_outcomes_skip_reason_gate_plan_and_markers(world: SimpleNamespace) -> None:
    with world.factory() as session:
        add_setup(
            session,
            world.org,
            symbol="ETHUSDT",
            decision={"risk_state": "nested_stage_below_minimum_on_demo"},
        )
        add_setup(
            session,
            world.org,
            symbol="SOLUSDT",
            state="EXPIRED",
            payload=nested_payload(state="FORMING", confirmed_index=None, stage="N1"),
        )
        add_setup(session, world.org, symbol="XRPUSDT", state="CONFIRMED")  # never evaluated
        setups = {s.symbol: s for s in load_day_setups(session, organization_id=world.org, day=DAY)}
    eth, sol, xrp = setups["ETHUSDT"], setups["SOLUSDT"], setups["XRPUSDT"]
    assert (eth.outcome, eth.skip_reason, eth.gate) == (
        "turned_down",
        "nested_stage_below_minimum_on_demo",
        "stage_1",
    )
    assert eth.reached_final_check is True
    assert (sol.outcome, sol.plan, sol.skip_reason) == ("never_confirmed", None, None)
    assert (xrp.outcome, xrp.skip_reason, xrp.reached_final_check) == (
        "turned_down",
        "not_evaluated",
        False,
    )
    assert eth.plan is not None
    assert (eth.plan.stop, eth.plan.targets, eth.plan.confirmed_at) == (
        Decimal("98"),
        (Decimal("104"),),
        CONFIRMED_AT,
    )
    kinds = {m.kind: m.time for m in eth.markers}
    # Index 30 is the candle closing at 10:00 (starts 09:45); 15m per index step.
    assert kinds["confirmation"] == CONFIRMED_AT - timedelta(minutes=15)
    assert kinds["pullback"] == CONFIRMED_AT - timedelta(minutes=15 * 4)
    assert kinds["impulse"] == CONFIRMED_AT - timedelta(minutes=15 * 7)
    assert kinds["pattern_start"] == CONFIRMED_AT - timedelta(minutes=15 * 11)


def test_tenant_scope_and_day_bounds(world: SimpleNamespace) -> None:
    other = uuid.uuid4()
    with world.factory() as session:
        session.add(models.Organization(id=other, name="Other"))
        add_setup(session, other)
        add_setup(session, world.org, observed_at=datetime(2026, 12, 1, 0, 0, tzinfo=UTC))
        assert load_day_setups(session, organization_id=world.org, day=DAY) == []


@pytest.mark.parametrize(
    ("code", "family", "gate"),
    [
        ("nested_stage_below_minimum_on_demo", "nested", "stage_1"),
        ("demo_liquidation_inside_stop_buffer", "nested", "liquidation_buffer"),
        ("demo_post_fill_liquidation_inside_buffer", "nested", "liquidation_buffer"),
        ("autonomous_symbol_position_open", "nested", "one_per_coin"),
        ("demo_prior_entry_requires_reconciliation", "sfp", "one_per_coin"),
        ("nested_against_4h_trend", "nested", "trend_4h"),
        ("dline_quote_reward_risk_below_minimum", "d_line", "reward_risk"),
        ("sfp_execution_plan_not_authorized", "sfp", "sfp_watch_only"),
        ("not_evaluated", "sfp", "sfp_watch_only"),
        ("not_evaluated", "nested", None),
        ("kill_switch_active", "nested", None),
    ],
)
def test_gate_mapping(code: str, family: str, gate: str | None) -> None:
    assert gate_for(code, family) == gate


# --------------------------------------------------------------------------- job


def _now(hours_after_day_end: float) -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC) + timedelta(hours=hours_after_day_end)


def _rows(w: SimpleNamespace) -> dict[date, ResearchDayReviewRow]:
    with w.factory() as session:
        return {r.day: r for r in session.scalars(select(ResearchDayReviewRow))}


def test_store_review_simulates_with_the_live_ladder_and_summarizes(world: SimpleNamespace) -> None:
    with world.factory() as session:
        add_setup(session, world.org, decision={"risk_state": "nested_against_4h_trend"})
        session.commit()
    reader = Reader(drop_at=CONFIRMED_AT + timedelta(minutes=5))  # stop before TP1
    with world.factory() as session:
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(1),
            read_candles=reader,
            ladder=ladder_settings(settings_for(world.org)),
        )
        session.commit()
    assert row.ladder == {
        "ladder_families": ["nested"],
        "tp1_r": "0.75",
        "nested_targets": "first_level",
        "breakeven": False,
        "runner_lookback_bars": 5,
    }
    setup = row.setups[0]
    # The candle after the entry opens at 97, through the 98 stop: filled at that open.
    assert setup["sim"]["status"] == "closed" and setup["sim"]["r"] == -1.5
    assert row.summary["reached_final_check"] == 1
    assert row.summary["all_eligible_r"] == -1.5
    trend = next(g for g in row.what_if if g["gate"] == "trend_4h")
    assert (trend["refused"], trend["simulated"], trend["losses"], trend["total_r"]) == (
        1,
        1,
        1,
        -1.5,
    )
    assert row.final is True  # the day is over and nothing is open
    assert set(reader.calls) == {("BTCUSDT", "5m"), ("BTCUSDT", "15m")}


def test_cycle_is_idempotent_within_the_hour_and_never_touches_guests(
    world: SimpleNamespace,
) -> None:
    with world.factory() as session:
        add_setup(
            session,
            world.org,
            observed_at=datetime(2026, 12, 1, 3, 0, tzinfo=UTC),
            payload=nested_payload(detected_at="2026-12-01T03:00:00+00:00"),
        )
        session.commit()
    settings = settings_for(world.org)
    reader = Reader(after=0.0)  # flat: the trade stays open
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    assert run_day_review_cycle(settings, world.factory, now=now, read_candles=reader) == 2
    first = _rows(world)
    assert set(first) == {date(2026, 12, 1), DAY}
    calls = len(reader.calls)
    later = now + timedelta(minutes=50)
    assert run_day_review_cycle(settings, world.factory, now=later, read_candles=reader) == 2
    # The second call skipped today (computed under an hour ago) and filled two more past
    # days, which have no setups: no candle read.
    assert len(reader.calls) == calls
    again = _rows(world)
    assert again[date(2026, 12, 1)].computed_at == first[date(2026, 12, 1)].computed_at
    # After an hour today is recomputed; the open trade is simulated again.
    hour_later = now + timedelta(hours=1, minutes=1)
    assert run_day_review_cycle(settings, world.factory, now=hour_later, read_candles=reader) >= 1
    assert len(reader.calls) > calls
    today = _rows(world)[date(2026, 12, 1)]
    assert today.final is False
    assert today.setups[0]["sim"]["status"] == "open"
    assert today.setups[0]["sim"]["r"] == first[date(2026, 12, 1)].setups[0]["sim"]["r"]
    with world.factory() as session:
        before = session.scalar(select(func.count()).select_from(ResearchDayReviewRow))
    guest_settings = settings_for(world.guest)
    assert run_day_review_cycle(guest_settings, world.factory, now=now, read_candles=reader) == 0
    with world.factory() as session:
        assert session.scalar(select(func.count()).select_from(ResearchDayReviewRow)) == before


def test_settled_setups_are_reused_without_reading_candles(world: SimpleNamespace) -> None:
    with world.factory() as session:
        add_setup(session, world.org, decision={"risk_state": "kill_switch_active"})
        session.commit()
    ladder = ladder_settings(settings_for(world.org))
    reader = Reader(drop_at=CONFIRMED_AT + timedelta(minutes=5))
    with world.factory() as session:
        first = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=datetime(2026, 11, 30, 18, tzinfo=UTC),
            read_candles=reader,
            ladder=ladder,
        )
        session.commit()
        stored = list(first.setups)
    reader.calls.clear()
    with world.factory() as session:
        second = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=datetime(2026, 11, 30, 19, tzinfo=UTC),
            read_candles=reader,
            ladder=ladder,
        )
        session.commit()
    assert reader.calls == []
    assert second.setups == stored


def test_past_day_is_computed_after_close_then_final(world: SimpleNamespace) -> None:
    with world.factory() as session:
        add_setup(session, world.org, decision={"risk_state": "open_journal"})
        session.commit()
    ladder = ladder_settings(settings_for(world.org))
    with world.factory() as session:
        store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=datetime(2026, 11, 30, 20, tzinfo=UTC),
            read_candles=Reader(after=0.0),
            ladder=ladder,
        )
        session.commit()
        # Computed before the close: due again once the day has closed.
        assert DAY in due_days(session, organization_id=world.org, now=_now(0.2))
    with world.factory() as session:
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(0.2),
            read_candles=Reader(after=0.0),
            ladder=ladder,
        )
        session.commit()
        assert row.final is False  # the simulated trade is still open
        # Three days after the close the review is final even with the trade open.
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(73),
            read_candles=Reader(after=0.0),
            ladder=ladder,
        )
        session.commit()
        assert row.final is True
        assert DAY not in due_days(session, organization_id=world.org, now=_now(74))
        assert len(due_days(session, organization_id=world.org, now=_now(74))) <= 2
    assert LOOKBACK_DAYS == 7


def test_a_closed_day_is_not_final_while_candles_could_not_be_read(
    world: SimpleNamespace,
) -> None:
    """A passing upstream failure must not freeze a day as "not simulated" for good."""

    with world.factory() as session:
        add_setup(session, world.org, decision={"risk_state": "open_journal"})
        session.commit()
    ladder = ladder_settings(settings_for(world.org))

    def down(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        raise RuntimeError("upstream unavailable")

    with world.factory() as session:
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(1),
            read_candles=down,
            ladder=ladder,
        )
        session.commit()
        assert row.setups[0]["sim"]["reason"] == "candles_unavailable"
        assert row.final is False
        assert DAY in due_days(session, organization_id=world.org, now=_now(2.5))
        # The next run reads candles again and settles the day.
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(2.5),
            read_candles=Reader(drop_at=CONFIRMED_AT + timedelta(minutes=5)),
            ladder=ladder,
        )
        session.commit()
        assert row.setups[0]["sim"]["status"] == "closed" and row.final is True
        # Past the horizon the day is final whatever happened.
        row.final = False
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(73),
            read_candles=down,
            ladder=ladder,
        )
        assert row.final is True


def test_one_setup_that_cannot_be_simulated_does_not_cost_the_day(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import day_review

    with world.factory() as session:
        add_setup(session, world.org, decision={"risk_state": "open_journal"})
        add_setup(session, world.org, symbol="ETHUSDT", decision={"risk_state": "open_journal"})
        session.commit()
    real = day_review.simulate
    seen: list[Any] = []

    def flaky(plan: Any, **kwargs: Any) -> Any:
        seen.append(plan)
        if len(seen) == 2:  # coins are simulated in name order: BTCUSDT, then ETHUSDT
            raise ValueError("unreadable plan")
        return real(plan, **kwargs)

    read = Reader(drop_at=CONFIRMED_AT + timedelta(minutes=5))
    monkeypatch.setattr(day_review, "simulate", flaky)
    with world.factory() as session:
        row = store_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(1),
            read_candles=read,
            ladder=ladder_settings(settings_for(world.org)),
        )
        session.commit()
    by_symbol = {s["symbol"]: s["sim"] for s in row.setups}
    assert by_symbol["BTCUSDT"]["status"] == "closed"
    assert by_symbol["ETHUSDT"] == {**by_symbol["ETHUSDT"], "reason": "simulation_error"}
    assert by_symbol["ETHUSDT"]["status"] == "not_simulated"
    assert row.final is False  # retried on the next run, until the horizon


def test_same_inputs_give_the_same_review(world: SimpleNamespace) -> None:
    with world.factory() as session:
        add_setup(session, world.org, decision={"risk_state": "nested_against_4h_trend"})
        add_setup(session, world.org, symbol="ETHUSDT", decision={"risk_state": "open_journal"})
        session.commit()
    ladder = ladder_settings(settings_for(world.org))
    with world.factory() as session:
        one = compute_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(5),
            read_candles=Reader(after=0.05),
            ladder=ladder,
        )
        two = compute_review(
            session,
            organization_id=world.org,
            day=DAY,
            now=_now(5),
            read_candles=Reader(after=0.05),
            ladder=ladder,
        )
    assert one == two
    assert [s["sim"]["status"] for s in one["setups"]] == ["open", "open"]  # runner still rising


def test_a_day_over_the_row_cap_says_it_shows_only_the_first_setups(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.day_review as day_review_module
    import app.services.day_review_setups as setups_module

    with world.factory() as session:
        for minutes in (0, 15, 30):
            add_setup(session, world.org, observed_at=CONFIRMED_AT + timedelta(minutes=minutes))
        session.commit()

    def review() -> ResearchDayReviewRow:
        with world.factory() as session:
            row = store_review(
                session,
                organization_id=world.org,
                day=DAY,
                now=_now(1),
                read_candles=Reader(),
                ladder=ladder_settings(settings_for(world.org)),
            )
            session.commit()
            return row

    untouched = review()
    assert "truncated" not in untouched.summary and untouched.summary["setups"] == 3
    for module in (setups_module, day_review_module):
        monkeypatch.setattr(module, "MAX_SETUP_ROWS", 2)
    capped = review()
    assert capped.summary["truncated"] is True and capped.summary["setup_row_limit"] == 2
    assert capped.summary["setups"] == len(capped.setups) == 2  # the earliest two
    monkeypatch.setattr(setups_module, "MAX_SETUP_ROWS", 3)
    with world.factory() as session:
        assert not setup_rows_truncated(session, organization_id=world.org, day=DAY)
