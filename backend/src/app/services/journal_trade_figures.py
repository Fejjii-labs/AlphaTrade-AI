"""The one definition of "a trade" and its win/loss figures.

Every screen that shows trade counts, win rate or P&L (Dashboard, Trades → Stats,
Autonomous per-strategy stats, comparison, setup evidence) calls this module, so
the same trades always give the same figures:

- A trade counts only when it was filled and closed. Cancelled, unfilled and
  zero-size orders that reached CLOSED are not trades (``is_unfilled_order``).
- Win / loss / breakeven come from net P&L only (``classify``). A stored result
  label never overrides the P&L, and with no recorded net P&L the trade is
  undecided: it counts as a trade but as neither a win nor a loss.
- Win rate = wins / (wins + losses); breakevens and undecided trades are out.
- Missing P&L stays missing: ``net_pnl`` is ``None`` when no counted trade has
  one, never zero.
- Row selection (which account / source a filter includes) is ``scope_rules``;
  the Dashboard, Stats and Autonomous stats all resolve it here.
- Bot trades record their strategy *version*; ``attach_strategies`` fills the
  strategy from it so they group under their strategy, not "Unassigned".
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ValidationAppError
from app.db.models import UserStrategyVersion
from app.repositories.journal_trades import (
    JournalTradeStatsRow,
    SourceVenueRule,
    VenueRequirement,
)
from app.schemas.common import JournalDashboardScope, JournalTradeSource, TradeResult

_ZERO = Decimal("0")

_S = JournalTradeSource
_ANY = VenueRequirement.ANY
_ON_DEMO = VenueRequirement.BLOFIN_DEMO
_OFF_DEMO = VenueRequirement.NOT_BLOFIN_DEMO
_REAL = VenueRequirement.REAL_VENUE
_NOT_REAL = VenueRequirement.NOT_REAL_VENUE

# The single source → scope mapping. Every (source, venue) pair lands in exactly
# one scope (enforced by tests). Writers, for the record:
# - MANUAL_DEMO_TEST: manual BloFin demo orders (plan venue fixed to BLOFIN_DEMO).
# - BLOFIN_DEMO_MANUAL: BloFin demo manual mirror and journal backfill.
# - PAPER_EXECUTION: canonical execution projector (venue PAPER_INTERNAL or
#   BLOFIN_DEMO on the linked plan revision) and position-linked paper rows.
# - PAPER_VALIDATION: paper-validation trades (internal simulation).
# - MANUAL: hand-logged trades; the mirror may reconcile one with a BloFin demo
#   close (external ref ``blofin-demo-…``), which makes it demo. Otherwise it is
#   real only with a recorded exchange and no paper evidence; else paper.
# - BLOFIN_LIVE_MANUAL: read-only mirror of hand trades on the live BloFin account
#   (exchange BLOFIN_LIVE, real money). Real scope only.
# - BACKTEST / IMPORTED / SYSTEM: backtest journal, CSV/backfill import, system.
SCOPE_RULES: Final[dict[JournalDashboardScope, tuple[SourceVenueRule, ...]]] = {
    JournalDashboardScope.DEMO: (
        SourceVenueRule(frozenset({_S.MANUAL_DEMO_TEST, _S.BLOFIN_DEMO_MANUAL}), _ANY),
        SourceVenueRule(frozenset({_S.PAPER_EXECUTION, _S.MANUAL}), _ON_DEMO),
    ),
    JournalDashboardScope.PAPER: (
        SourceVenueRule(frozenset({_S.PAPER_VALIDATION}), _ANY),
        SourceVenueRule(frozenset({_S.PAPER_EXECUTION}), _OFF_DEMO),
        SourceVenueRule(frozenset({_S.MANUAL}), _NOT_REAL),
    ),
    JournalDashboardScope.REAL: (SourceVenueRule(frozenset({_S.MANUAL}), _REAL),),
    JournalDashboardScope.REAL_MONEY: (SourceVenueRule(frozenset({_S.BLOFIN_LIVE_MANUAL}), _ANY),),
    JournalDashboardScope.BACKTEST: (SourceVenueRule(frozenset({_S.BACKTEST}), _ANY),),
    JournalDashboardScope.IMPORTED: (SourceVenueRule(frozenset({_S.IMPORTED}), _ANY),),
    JournalDashboardScope.SYSTEM: (SourceVenueRule(frozenset({_S.SYSTEM}), _ANY),),
}

DEFAULT_SCOPE: Final = JournalDashboardScope.DEMO


def scope_rules(
    scope: JournalDashboardScope, source: JournalTradeSource | None = None
) -> tuple[SourceVenueRule, ...]:
    """The scope's rules, optionally narrowed to one source inside the scope."""
    rules = SCOPE_RULES[scope]
    if source is None:
        return rules
    narrowed = tuple(
        SourceVenueRule(frozenset({source}), rule.venue) for rule in rules if source in rule.sources
    )
    if not narrowed:
        raise ValidationAppError(
            f"Source {source.value!r} is not part of the {scope.value!r} scope.",
            details={"scope": scope.value, "source": source.value},
        )
    return narrowed


def scope_sources(rules: Sequence[SourceVenueRule]) -> list[JournalTradeSource]:
    """Every source a rule set can include, sorted."""
    return sorted({s for rule in rules for s in rule.sources})


def classify(row: JournalTradeStatsRow) -> TradeResult | None:
    """Win / loss / breakeven from net P&L alone; ``None`` (undecided) without it."""
    if row.net_pnl is None:
        return None
    if row.net_pnl > 0:
        return TradeResult.WIN
    if row.net_pnl < 0:
        return TradeResult.LOSS
    return TradeResult.BREAKEVEN


_VENUE_BACKED: Final = frozenset(
    {
        JournalTradeSource.BLOFIN_DEMO_MANUAL,
        JournalTradeSource.BLOFIN_LIVE_MANUAL,
        JournalTradeSource.MANUAL_DEMO_TEST,
        JournalTradeSource.PAPER_EXECUTION,
    }
)
_UNFILLED_MARKERS: Final = ("cancel", "unfilled")


def is_unfilled_order(row: JournalTradeStatsRow) -> bool:
    """A cancelled/unfilled order that reached CLOSED; never a trade."""
    reason = (row.exit_reason or "").lower()
    if any(marker in reason for marker in _UNFILLED_MARKERS):
        return True
    if row.size is not None and row.size <= 0:
        return True
    # A venue-backed row with no BloFin P&L and no entry or exit fill price
    # never traded. A row with recorded net PnL is always a trade.
    return (
        row.source in _VENUE_BACKED
        and row.net_pnl is None
        and (row.entry_price is None or row.exit_price is None)
    )


def countable_rows(rows: Iterable[JournalTradeStatsRow]) -> list[JournalTradeStatsRow]:
    """The rows that are trades: filled and closed (callers fetch CLOSED rows only)."""
    return [row for row in rows if not is_unfilled_order(row)]


def label_conflicts(rows: Iterable[JournalTradeStatsRow]) -> int:
    """Rows whose recorded result disagrees with their net-P&L classification."""
    return sum(
        1
        for row in rows
        if row.net_pnl is not None
        and row.result != TradeResult.OPEN
        and row.result != classify(row)
    )


@dataclass(frozen=True, slots=True)
class TradeTally:
    """Counts and P&L of a set of countable trades. ``None`` P&L means none recorded."""

    trade_count: int = 0
    wins: int = 0
    losses: int = 0
    breakeven: int = 0
    pnl_sample_count: int = 0
    net_pnl: Decimal | None = None
    gross_profit: Decimal = _ZERO
    gross_loss: Decimal = _ZERO

    @property
    def win_rate(self) -> float | None:
        """wins / (wins + losses); breakeven and undecided trades are out."""
        decided = self.wins + self.losses
        return self.wins / decided if decided else None


def tally(rows: Sequence[JournalTradeStatsRow]) -> TradeTally:
    """Count already-countable rows. Callers pass ``countable_rows(...)`` output."""
    wins = losses = breakeven = 0
    gross_profit = gross_loss = _ZERO
    pnls: list[Decimal] = []
    for row in rows:
        result = classify(row)
        if row.net_pnl is not None:
            pnls.append(row.net_pnl)
        if result == TradeResult.WIN and row.net_pnl is not None:
            wins += 1
            gross_profit += row.net_pnl
        elif result == TradeResult.LOSS and row.net_pnl is not None:
            losses += 1
            gross_loss += row.net_pnl
        elif result == TradeResult.BREAKEVEN:
            breakeven += 1
    return TradeTally(
        trade_count=len(rows),
        wins=wins,
        losses=losses,
        breakeven=breakeven,
        pnl_sample_count=len(pnls),
        net_pnl=sum(pnls, _ZERO) if pnls else None,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
    )


def strategy_owner_by_version(
    session: Session, version_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Strategy id for each strategy version id."""
    if not version_ids:
        return {}
    found = session.execute(
        select(UserStrategyVersion.id, UserStrategyVersion.strategy_id).where(
            UserStrategyVersion.id.in_(set(version_ids))
        )
    ).all()
    return {row[0]: row[1] for row in found}


def attach_strategies(
    session: Session, rows: Sequence[JournalTradeStatsRow]
) -> list[JournalTradeStatsRow]:
    """Fill ``user_strategy_id`` from the strategy version when the row has none.

    Bot trades record their version but not the strategy. Grouping only; nothing
    stored changes.
    """
    owner = strategy_owner_by_version(
        session,
        {
            row.strategy_version_id
            for row in rows
            if row.user_strategy_id is None and row.strategy_version_id is not None
        },
    )
    if not owner:
        return list(rows)
    return [
        replace(row, user_strategy_id=owner[row.strategy_version_id])
        if row.user_strategy_id is None and row.strategy_version_id in owner
        else row
        for row in rows
    ]
