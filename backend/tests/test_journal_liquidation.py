"""Liquidation label on mirrored BloFin closes and the stats that exclude them (fixtures)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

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
from app.services.journal_liquidation import (
    FULL_MARGIN_LOSS_EXIT_REASON,
    FULL_MARGIN_LOSS_TAG,
    LIQUIDATION_EXIT_REASON,
    LIQUIDATION_TAG,
)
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


def _tags(row: JournalTrade) -> list[str]:
    return list(row.tags or [])


def _liquidated(row: JournalTrade) -> bool:
    return row.exit_reason == LIQUIDATION_EXIT_REASON and LIQUIDATION_TAG in _tags(row)


def _full_loss(row: JournalTrade) -> bool:
    return (
        row.exit_reason == FULL_MARGIN_LOSS_EXIT_REASON
        and FULL_MARGIN_LOSS_TAG in _tags(row)
        and LIQUIDATION_TAG not in _tags(row)
    )


def _unlabelled(row: JournalTrade) -> bool:
    return (
        row.exit_reason not in {LIQUIDATION_EXIT_REASON, FULL_MARGIN_LOSS_EXIT_REASON}
        and LIQUIDATION_TAG not in _tags(row)
        and FULL_MARGIN_LOSS_TAG not in _tags(row)
    )


def _categorise(bundle: dict[str, Any], index: int, category: str, leg: int = 0) -> None:
    next(o for o in bundle["orders"] if o["orderId"] == f"five-close{index}-{leg}")[
        "orderCategory"
    ] = category


def test_liquidation_order_category_marks_a_liquidation(session: Session) -> None:
    bundle = _five_closes()
    _categorise(bundle, 0, "full_liquidation")
    bundle["history"][0].update(realizedPnlRatio="-0.2", liquidationPositions="0")
    _apply_five(session, bundle)
    assert _liquidated(_by_symbol(session, "BTCUSDT"))
    assert all(_unlabelled(r) for r in _rows(session) if r.symbol != "BTCUSDT")


def test_partial_liquidation_category_marks_a_liquidation(session: Session) -> None:
    bundle = _five_closes()
    _categorise(bundle, 1, "partial_liquidation")
    _apply_five(session, bundle)
    assert _liquidated(_by_symbol(session, "ETHUSDT"))


def test_liquidation_positions_alone_marks_a_liquidation(session: Session) -> None:
    bundle = _five_closes()
    bundle["history"][2].update(realizedPnlRatio="-0.2", liquidationPositions="1")
    _apply_five(session, bundle)
    assert _liquidated(_by_symbol(session, "SOLUSDT"))


def test_adl_and_normal_categories_are_not_liquidations(session: Session) -> None:
    bundle = _five_closes()
    _categorise(bundle, 0, "adl")
    _categorise(bundle, 1, "normal")
    _categorise(bundle, 2, "sl")
    _apply_five(session, bundle)
    assert all(_unlabelled(row) for row in _rows(session))


def test_ratio_at_or_below_minus_one_without_a_liquidation_order_lost_full_margin(
    session: Session,
) -> None:
    bundle = _five_closes()
    _categorise(bundle, 0, "normal")
    bundle["history"][0].update(realizedPnlRatio="-6.59", liquidationPositions="0")
    bundle["history"][1].update(realizedPnlRatio="-1")  # no category at all
    _apply_five(session, bundle)
    assert _full_loss(_by_symbol(session, "BTCUSDT"))
    assert _full_loss(_by_symbol(session, "ETHUSDT"))
    assert not _liquidated(_by_symbol(session, "BTCUSDT"))


def test_a_liquidation_order_wins_over_a_deep_ratio(session: Session) -> None:
    bundle = _five_closes()
    _categorise(bundle, 0, "full_liquidation")
    bundle["history"][0].update(realizedPnlRatio="-3")
    _apply_five(session, bundle)
    row = _by_symbol(session, "BTCUSDT")
    assert _liquidated(row) and FULL_MARGIN_LOSS_TAG not in _tags(row)


def test_without_the_closing_orders_a_deep_ratio_is_only_lost_full_margin(
    session: Session,
) -> None:
    bundle = _five_closes()
    _categorise(bundle, 0, "full_liquidation")
    bundle["history"][0].update(realizedPnlRatio="-3")
    bundle["orders"] = [o for o in bundle["orders"] if o["orderId"] != "five-close0-0"]
    _apply_five(session, bundle)
    assert _full_loss(_by_symbol(session, "BTCUSDT"))


def test_a_normal_loss_above_minus_one_gets_no_label(session: Session) -> None:
    bundle = _five_closes()
    bundle["history"][0].update(realizedPnlRatio="-0.99", liquidationPositions="0")
    bundle["history"][1].update(realizedPnlRatio="-0.24")  # missing liquidationPositions is fine
    _apply_five(session, bundle)
    assert all(_unlabelled(row) for row in _rows(session))


def test_full_margin_loss_is_judged_by_the_final_close(session: Session) -> None:
    # XRP closes in two slices. A deep ratio on the first partial close is not a label.
    bundle = _five_closes()
    first, last = bundle["history"][3], bundle["history"][4]
    first["realizedPnlRatio"], last["realizedPnlRatio"] = "-1.5", "-0.1"
    _apply_five(session, bundle)
    assert _unlabelled(_by_symbol(session, "XRPUSDT"))

    bundle = _five_closes()
    first, last = bundle["history"][3], bundle["history"][4]
    first["realizedPnlRatio"], last["realizedPnlRatio"] = "-0.1", "-1.2"
    _apply_five(session, bundle)
    assert _full_loss(_by_symbol(session, "XRPUSDT"))


def test_liquidation_order_on_any_closing_leg_marks_the_position(session: Session) -> None:
    bundle = _five_closes()
    _categorise(bundle, 3, "full_liquidation", leg=0)
    _apply_five(session, bundle)
    assert _liquidated(_by_symbol(session, "XRPUSDT"))


def test_existing_ratio_labelled_liquidation_is_relabelled_full_margin_loss(
    session: Session,
) -> None:
    """A row #603's ratio rule called "liquidation" becomes full_margin_loss when no liquidation
    order exists, and a real liquidation order turns it back; only the label changes."""
    bundle = _five_closes()
    _apply_five(session, bundle)
    row = _by_symbol(session, "BTCUSDT")
    row_id, net = row.id, row.net_pnl
    # State written by #603: exit_reason "liquidation" and the liquidation tag.
    row.exit_reason = LIQUIDATION_EXIT_REASON
    row.tags = [*_tags(row), LIQUIDATION_TAG]
    session.commit()

    bundle["history"][0].update(realizedPnlRatio="-3.03", liquidationPositions="0")
    report = cast(MirrorReport, _apply_five(session, bundle))
    after = _by_symbol(session, "BTCUSDT")
    assert after.id == row_id and report.created == 0
    assert _full_loss(after) and after.net_pnl == net
    assert "pnl-verified" in _tags(after)

    _categorise(bundle, 0, "full_liquidation")
    _apply_five(session, bundle)
    assert _liquidated(_by_symbol(session, "BTCUSDT"))

    bundle["history"][0]["realizedPnlRatio"] = "-0.4"
    _categorise(bundle, 0, "normal")  # label is recomputed, never sticky
    _apply_five(session, bundle)
    healed = _by_symbol(session, "BTCUSDT")
    assert _unlabelled(healed) and healed.exit_reason == "closed"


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


def test_stats_show_both_blocks_and_net_pnl_excluding_both() -> None:
    rows = [
        _stats_row("-6000", "liquidation"),
        _stats_row("-2600", LIQUIDATION_EXIT_REASON),
        _stats_row("-900", "full_margin_loss"),
        _stats_row("150", "closed"),
        _stats_row("-50", "closed"),
    ]
    for stats in (_compute_metrics(rows), summarize(rows)):
        assert stats.liquidation_count == 2
        assert stats.liquidation_net_pnl == Decimal("-8600")
        assert stats.full_margin_loss_count == 1
        assert stats.full_margin_loss_net_pnl == Decimal("-900")
        assert stats.net_pnl_excluding_liquidations == Decimal("100")
        # Everything else still includes them.
        total = getattr(stats, "net_pnl", None) or getattr(stats, "net_pnl_total", None)
        assert total == Decimal("-9400")
        assert stats.trade_count == 5 and stats.wins == 1 and stats.losses == 4
        assert stats.win_rate == 0.2


def test_stats_with_one_label_only_leave_the_other_block_empty() -> None:
    rows = [_stats_row("-900", "full_margin_loss"), _stats_row("150", "closed")]
    for stats in (_compute_metrics(rows), summarize(rows)):
        assert stats.liquidation_count == 0 and stats.liquidation_net_pnl is None
        assert stats.full_margin_loss_count == 1
        assert stats.net_pnl_excluding_liquidations == Decimal("150")


def test_stats_without_labels_carry_no_figures() -> None:
    rows = [_stats_row("150", "closed"), _stats_row("-50")]
    for stats in (_compute_metrics(rows), summarize(rows)):
        assert stats.liquidation_count == 0 and stats.full_margin_loss_count == 0
        assert stats.liquidation_net_pnl is None and stats.full_margin_loss_net_pnl is None
        assert stats.net_pnl_excluding_liquidations is None
