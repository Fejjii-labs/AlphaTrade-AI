"""How liquidated and full-margin-loss journal trades are marked, and what detects them.

Two different facts, kept apart (measured read-only on the live account, 1 Sep - 1 Dec 2026):

* **Liquidated** is BloFin's own statement. Orders-history carries ``orderCategory`` with values
  ``normal``, ``sl``, ``tp`` and ``full_liquidation`` (``partial_liquidation`` and ``adl`` exist
  per BloFin's API but were not seen). A position is liquidated when an order linked to it has
  ``orderCategory`` ``full_liquidation`` or ``partial_liquidation``, or positions-history reports
  ``liquidationPositions`` > 0. ``adl`` (auto-deleveraging) is not a liquidation. Positions-history
  ``liquidationPositions`` was 0 on every row measured, so it is not reliable alone.
* **Lost full margin** is the P&L fact: not liquidated, and the final closing slice's
  ``realizedPnlRatio`` (P&L / margin) is at or below -1. Margin can have been added before a normal
  market or limit order closed the trade (BEAT, HBAR, NATGAS, RAVE on 10 Nov lost more than their
  whole margin this way).

If a position's closing orders were not read in the window it cannot be called liquidated; the
ratio rule then gives "lost full margin".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

LIQUIDATION_EXIT_REASON = "liquidation"
LIQUIDATION_TAG = "liquidation"
FULL_MARGIN_LOSS_EXIT_REASON = "full_margin_loss"
FULL_MARGIN_LOSS_TAG = "full-margin-loss"
# realizedPnlRatio at or below this means the final close lost the whole margin.
LIQUIDATION_RATIO_THRESHOLD = Decimal("-1")
# BloFin orderCategory values that mean the venue liquidated (part of) the position.
LIQUIDATION_ORDER_CATEGORIES = frozenset({"full_liquidation", "partial_liquidation"})


def is_liquidation_category(category: object) -> bool:
    """True for a BloFin ``orderCategory`` that is a liquidation (``adl`` is not)."""
    return isinstance(category, str) and category.strip().lower() in LIQUIDATION_ORDER_CATEGORIES


def is_liquidation_exit(exit_reason: str | None) -> bool:
    """True when a journal row's ``exit_reason`` marks a liquidation."""
    return exit_reason == LIQUIDATION_EXIT_REASON


def is_full_margin_loss_exit(exit_reason: str | None) -> bool:
    """True when a journal row's ``exit_reason`` marks a full-margin loss."""
    return exit_reason == FULL_MARGIN_LOSS_EXIT_REASON


@dataclass(frozen=True, slots=True)
class LabelFigures:
    """Counts and net P&L of liquidations and full-margin losses among a set of trades."""

    liquidation_count: int
    liquidation_net_pnl: Decimal | None
    full_margin_loss_count: int
    full_margin_loss_net_pnl: Decimal | None
    net_pnl_excluding_both: Decimal | None


def label_figures(rows: Iterable[tuple[str | None, Decimal | None]]) -> LabelFigures:
    """``rows`` are (exit_reason, net_pnl). P&L figures are set only when their count is above 0
    (the exclusion figure when either is); a trade without recorded P&L adds to the counts only."""
    zero = Decimal("0")
    items = list(rows)
    liq = [pnl for reason, pnl in items if is_liquidation_exit(reason)]
    full = [pnl for reason, pnl in items if is_full_margin_loss_exit(reason)]
    rest = sum(
        (
            pnl
            for reason, pnl in items
            if pnl is not None
            and not is_liquidation_exit(reason)
            and not is_full_margin_loss_exit(reason)
        ),
        zero,
    )
    return LabelFigures(
        liquidation_count=len(liq),
        liquidation_net_pnl=sum((p for p in liq if p is not None), zero) if liq else None,
        full_margin_loss_count=len(full),
        full_margin_loss_net_pnl=sum((p for p in full if p is not None), zero) if full else None,
        net_pnl_excluding_both=rest if liq or full else None,
    )
