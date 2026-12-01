"""How a liquidated journal trade is marked, and the thresholds that detect one.

BloFin positions-history does not reliably flag liquidations: measured on a live
account (9-12 Nov 2026), ``liquidationPositions`` was "0" on every row, including
four rows the owner confirmed were liquidations. ``realizedPnlRatio`` (P&L as a
share of the position's margin) was -1.36 to -6.59 on those four and between
-0.24 and +0.73 on every other row. In isolated margin a loss of 100% or more of
the margin is only possible through liquidation, so a ratio at or below -1 is
treated as one.
"""

from __future__ import annotations

from decimal import Decimal

LIQUIDATION_EXIT_REASON = "liquidation"
LIQUIDATION_TAG = "liquidation"
# realizedPnlRatio at or below this marks a liquidation.
LIQUIDATION_RATIO_THRESHOLD = Decimal("-1")


def is_liquidation_exit(exit_reason: str | None) -> bool:
    """True when a journal row's ``exit_reason`` marks a liquidation."""
    return exit_reason == LIQUIDATION_EXIT_REASON
