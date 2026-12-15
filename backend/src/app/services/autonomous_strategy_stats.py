"""Per-strategy journal trade stats for the Autonomous Trading page.

Read-only. Rows, counts, win rate and P&L come from the shared definition in
``journal_trade_figures`` (the same one the Dashboard and Trades -> Stats use):
the rows are the Dashboard's rows for one account scope (default ``demo``), a
trade counts only when filled and closed, win/loss come from net P&L, and a
missing P&L stays null.

Bot trades record the strategy *version*, not the strategy, so each row's
strategy is ``coalesce(user_strategy_id, the version's strategy)``. Journal rows
linked to a strategy the caller does not own in this organization (deleted, or
foreign) are folded into ``unattributed`` so totals still add up.

Setup detections with a null organization (global scan rows) are deliberately
not shown: ``last_setup_at`` reflects only detections tagged with the caller's
organization.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.autonomous_trading_settings import AutonomousTradingSettingsRow
from app.db.models import SetupDetectionRecord, UserStrategy
from app.repositories.journal_trades import (
    JournalTradeRepository,
    JournalTradeStatsRow,
    SourceVenueRule,
)
from app.schemas.autonomous_strategy_stats import (
    AutonomousStrategyStatsView,
    StrategyStatsRow,
    StrategyTradeStats,
)
from app.schemas.common import JournalDashboardScope, JournalTradeSource
from app.services.autonomous_trading_settings_service import saved_strategy_ids
from app.services.display_names import strategy_label
from app.services.journal_trade_figures import (
    DEFAULT_SCOPE,
    attach_strategies,
    countable_rows,
    scope_rules,
    scope_sources,
    strategy_owner_by_version,
    tally,
)

# Matches the Dashboard's row cap, so both read the same most-recent window.
DEFAULT_MAX_ROWS = 10_000


class AutonomousStrategyStatsService:
    def __init__(self, session: Session, *, max_rows: int = DEFAULT_MAX_ROWS) -> None:
        self._session = session
        self._trades = JournalTradeRepository(session)
        self._max_rows = max_rows

    def view(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        scope: JournalDashboardScope = DEFAULT_SCOPE,
        source: JournalTradeSource | None = None,
    ) -> AutonomousStrategyStatsView:
        strategies = self._session.scalars(
            select(UserStrategy)
            .where(
                UserStrategy.organization_id == organization_id,
                UserStrategy.user_id == user_id,
            )
            .order_by(UserStrategy.enabled.desc(), UserStrategy.name.asc())
        ).all()
        rules = scope_rules(scope, source)
        stats = self._trade_stats(
            organization_id=organization_id,
            user_id=user_id,
            rules=rules,
            owned={row.id for row in strategies},
        )
        setups = self._last_setups(
            organization_id=organization_id,
            setup_names={row.setup_type.value for row in strategies},
        )
        settings_row = self._session.scalar(
            select(AutonomousTradingSettingsRow).where(
                AutonomousTradingSettingsRow.organization_id == organization_id,
                AutonomousTradingSettingsRow.user_id == user_id,
            )
        )
        every = settings_row is not None and settings_row.strategy_scope == "all_eligible"
        selected = set() if settings_row is None else set(saved_strategy_ids(settings_row))
        return AutonomousStrategyStatsView(
            strategies=[
                StrategyStatsRow(
                    strategy_id=row.id,
                    name=strategy_label(row.name),
                    setup_type=row.setup_type.value,
                    enabled=bool(row.enabled),
                    paper_eligible=bool(row.paper_eligible),
                    # In all_eligible mode the bot may use any enabled, paper-eligible
                    # strategy; approval is re-checked per setup.
                    bot_selected=(
                        bool(row.enabled and row.paper_eligible) if every else row.id in selected
                    ),
                    last_setup_at=setups.get(row.setup_type.value),
                    stats=stats.get(row.id, StrategyTradeStats()),
                )
                for row in strategies
            ],
            unattributed=stats.get(None, StrategyTradeStats()),
            scope=scope,
            excluded_sources=[
                s.value for s in JournalTradeSource if s not in set(scope_sources(rules))
            ],
            counted_sources=[s.value for s in scope_sources(rules)],
        )

    def _trade_stats(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        rules: Sequence[SourceVenueRule],
        owned: set[uuid.UUID],
    ) -> dict[uuid.UUID | None, StrategyTradeStats]:
        rows, _truncated = self._trades.fetch_dashboard_rows(
            organization_id=organization_id,
            user_id=user_id,
            rules=rules,
            max_rows=self._max_rows,
        )
        grouped: dict[uuid.UUID | None, list[JournalTradeStatsRow]] = defaultdict(list)
        for row in attach_strategies(self._session, countable_rows(rows)):
            # Links to a strategy the caller does not own here (deleted/foreign)
            # are folded into unattributed instead of silently disappearing.
            grouped[row.user_strategy_id if row.user_strategy_id in owned else None].append(row)

        open_counts: dict[uuid.UUID | None, int] = defaultdict(int)
        open_rows = self._trades.count_open_trades_by_strategy(
            organization_id=organization_id, user_id=user_id, rules=rules
        )
        owner_by_version = strategy_owner_by_version(
            self._session, {version for _s, version, _n in open_rows if version is not None}
        )
        for strategy_id, version_id, count in open_rows:
            resolved = (
                strategy_id or owner_by_version.get(version_id) if version_id else strategy_id
            )
            open_counts[resolved if resolved in owned else None] += count

        stats: dict[uuid.UUID | None, StrategyTradeStats] = {}
        for key in grouped.keys() | open_counts.keys():
            bucket = grouped.get(key, [])
            counts = tally(bucket)
            times = [row.effective_time for row in bucket if row.effective_time is not None]
            stats[key] = StrategyTradeStats(
                closed_trades=counts.trade_count,
                wins=counts.wins,
                losses=counts.losses,
                breakeven=counts.breakeven,
                win_rate=counts.win_rate,
                net_pnl=counts.net_pnl,
                open_positions=open_counts.get(key, 0),
                last_trade_at=max(times) if times else None,
            )
        return stats

    def _last_setups(
        self, *, organization_id: uuid.UUID, setup_names: set[str]
    ) -> dict[str, datetime]:
        if not setup_names:
            return {}
        rows = self._session.execute(
            select(SetupDetectionRecord.setup_name, func.max(SetupDetectionRecord.detected_at))
            .where(
                SetupDetectionRecord.organization_id == organization_id,
                SetupDetectionRecord.setup_name.in_(setup_names),
            )
            .group_by(SetupDetectionRecord.setup_name)
        ).all()
        return {name: at for name, at in rows if at is not None}
