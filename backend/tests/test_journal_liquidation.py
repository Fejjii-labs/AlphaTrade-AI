"""Liquidation label on mirrored BloFin closes and the stats that exclude them (fixtures)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

import pytest
from sqlalchemy.orm import Session

from app.db.models import JournalTrade, Organization, User
from app.repositories.journal_trades import JournalTradeStatsRow
from app.schemas.common import (
    JournalEntryMethod,
    JournalTradeSource,
    MarketRegime,
    TradeDirection,
    TradeResult,
)
from app.services.blofin_demo_manual_mirror import MirrorReport
from app.services.journal_liquidation import LIQUIDATION_EXIT_REASON, LIQUIDATION_TAG
from app.services.journal_performance_dashboard_service import summarize
from app.services.journal_statistics_service import _compute_metrics
from tests.test_blofin_demo_manual_mirror import (  # noqa: F401 - fixtures and helpers
    ORG,
    USER,
    _apply_five,
    _engine,
    _five_closes,
    _pinned_mirror_account,
    _rows,
)


@pytest.fixture
def session() -> Iterator[Session]:
    with _engine()() as current:
        current.add(Organization(id=ORG, name="Liquidation Org"))
        current.add(User(id=USER, email="liq@test.example", hashed_password="not-a-real-hash"))
        current.commit()
        yield current


def _by_symbol(session: Session, symbol: str) -> JournalTrade:
    return next(row for row in _rows(session) if row.symbol == symbol)


def _marked(row: JournalTrade) -> bool:
    return row.exit_reason == LIQUIDATION_EXIT_REASON and LIQUIDATION_TAG in (row.tags or [])


def test_ratio_at_or_below_minus_one_marks_a_liquidation(session: Session) -> None:
    bundle = _five_closes()
    bundle["history"][0].update(realizedPnlRatio="-1.36", liquidationPositions="0")
    bundle["history"][1].update(realizedPnlRatio="-1", liquidationPositions="0")
    _apply_five(session, bundle)
    assert _marked(_by_symbol(session, "BTCUSDT"))
    assert _marked(_by_symbol(session, "ETHUSDT"))


def test_liquidation_positions_marks_a_liquidation_even_with_a_small_ratio(
    session: Session,
) -> None:
    bundle = _five_closes()
    bundle["history"][2].update(realizedPnlRatio="-0.2", liquidationPositions="1")
    _apply_five(session, bundle)
    assert _marked(_by_symbol(session, "SOLUSDT"))


def test_a_normal_loss_above_minus_one_is_not_marked(session: Session) -> None:
    bundle = _five_closes()
    bundle["history"][0].update(realizedPnlRatio="-0.99", liquidationPositions="0")
    bundle["history"][1].update(realizedPnlRatio="-0.24")  # missing liquidationPositions is fine
    _apply_five(session, bundle)
    for row in _rows(session):
        assert not _marked(row)
        assert row.exit_reason != LIQUIDATION_EXIT_REASON
        assert LIQUIDATION_TAG not in (row.tags or [])


def test_multi_slice_position_is_judged_by_its_final_close(session: Session) -> None:
    # XRP closes in two slices (h3-0, h3-1). A deep ratio on the first partial close is a
    # manual close, not a liquidation; a deep ratio on the final close is one.
    bundle = _five_closes()
    first, last = bundle["history"][3], bundle["history"][4]
    first["realizedPnlRatio"], last["realizedPnlRatio"] = "-1.5", "-0.1"
    _apply_five(session, bundle)
    assert not _marked(_by_symbol(session, "XRPUSDT"))

    bundle = _five_closes()
    first, last = bundle["history"][3], bundle["history"][4]
    first["realizedPnlRatio"], last["realizedPnlRatio"] = "-0.1", "-1.2"
    _apply_five(session, bundle)
    assert _marked(_by_symbol(session, "XRPUSDT"))


def test_liquidation_positions_on_any_slice_marks_the_position(session: Session) -> None:
    bundle = _five_closes()
    bundle["history"][3]["liquidationPositions"] = "1"
    _apply_five(session, bundle)
    assert _marked(_by_symbol(session, "XRPUSDT"))


def test_existing_row_gets_the_label_when_read_again_and_loses_it_if_wrong(
    session: Session,
) -> None:
    bundle = _five_closes()
    _apply_five(session, bundle)  # first read: no ratio fields, as before this feature
    before = _by_symbol(session, "BTCUSDT")
    assert not _marked(before)
    row_id, net = before.id, before.net_pnl

    bundle["history"][0].update(realizedPnlRatio="-3.03", liquidationPositions="0")
    report = cast(MirrorReport, _apply_five(session, bundle))
    after = _by_symbol(session, "BTCUSDT")
    assert after.id == row_id and report.created == 0 and report.updated >= 1
    assert _marked(after)
    assert after.net_pnl == net  # only the label changed
    assert "pnl-verified" in after.tags  # existing venue tags survive

    bundle["history"][0]["realizedPnlRatio"] = "-0.4"  # label is recomputed, never sticky
    _apply_five(session, bundle)
    healed = _by_symbol(session, "BTCUSDT")
    assert not _marked(healed) and healed.exit_reason == "closed"


def _stats_row(pnl: str, exit_reason: str | None = None) -> JournalTradeStatsRow:
    return JournalTradeStatsRow(
        id=uuid.uuid4(),
        source=JournalTradeSource.BLOFIN_LIVE_MANUAL,
        entry_method=JournalEntryMethod.AUTO,
        symbol="BEATUSDT",
        timeframe="manual",
        market_regime=MarketRegime.UNKNOWN,
        setup_id=None,
        user_strategy_id=None,
        strategy_version_id=None,
        result=TradeResult.WIN if Decimal(pnl) > 0 else TradeResult.LOSS,
        net_pnl=Decimal(pnl),
        gross_pnl=None,
        fees=None,
        funding=None,
        slippage=None,
        planned_risk_amount=None,
        mfe_amount=None,
        mae_amount=None,
        available_profit=None,
        realized_vs_available_pct=None,
        direction=TradeDirection.LONG,
        planned_entry_price=None,
        entry_price=None,
        exit_reason=exit_reason,
        strategy_label=None,
        effective_time=datetime(2026, 11, 10, tzinfo=UTC),
    )


def test_stats_show_net_pnl_excluding_liquidations_and_keep_the_other_figures() -> None:
    rows = [
        _stats_row("-6000", "liquidation"),
        _stats_row("-2600", LIQUIDATION_EXIT_REASON),
        _stats_row("150", "closed"),
        _stats_row("-50", "closed"),
    ]
    for stats in (_compute_metrics(rows), summarize(rows)):
        assert stats.liquidation_count == 2
        assert stats.net_pnl_excluding_liquidations == Decimal("100")
        # Everything else still includes the liquidations.
        total = getattr(stats, "net_pnl", None) or getattr(stats, "net_pnl_total", None)
        assert total == Decimal("-8500")
        assert stats.trade_count == 4 and stats.wins == 1 and stats.losses == 3
        assert stats.win_rate == 0.25


def test_stats_without_liquidations_carry_no_exclusion_figure() -> None:
    rows = [_stats_row("150", "closed"), _stats_row("-50")]
    for stats in (_compute_metrics(rows), summarize(rows)):
        assert stats.liquidation_count == 0
        assert stats.net_pnl_excluding_liquidations is None
