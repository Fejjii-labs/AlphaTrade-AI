"""Synthetic data for a guest demo sandbox.

``seed_guest_sandbox`` fills a freshly created sandbox organization with clearly fictional data:
bot, demo, paper and "Real money" journal trades, strategies, settings, notes, ratings and a
small Knowledge base. It flushes but never commits (the caller owns the transaction), makes no
network call, and arms nothing: strategies are disabled, no execution account, order or venue
command exists, and Telegram is not connected.

Deterministic: ids derive from the organization id and numbers from a fixed seed, and dates are
relative to ``now``, so one ``now`` always produces the same figures.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.guest_sandbox import GUEST_SEED_SOURCE
from app.services.guest_demo_seed_bot import seed_bot_trades
from app.services.guest_demo_seed_common import SeedContext
from app.services.guest_demo_seed_content import seed_content
from app.services.guest_demo_seed_hand import seed_hand_trades
from app.services.guest_demo_seed_setup import seed_settings, seed_strategies
from app.services.guest_demo_seed_sfp import seed_sfp_ratings
from app.services.guest_demo_seed_telegram import seed_telegram_instructions

logger = structlog.get_logger(__name__)

__all__ = ["GUEST_SEED_SOURCE", "GuestSeedReport", "seed_guest_sandbox"]


@dataclass(frozen=True, slots=True)
class GuestSeedReport:
    """What was seeded, per area."""

    journal_trades: int = 0
    bot_trades: int = 0
    demo_trades: int = 0
    paper_trades: int = 0
    real_money_trades: int = 0
    strategies: int = 0
    strategy_versions: int = 0
    sfp_ratings: int = 0
    sfp_ratings_answered: int = 0
    journal_entries: int = 0
    memory_notes: int = 0
    lessons: int = 0
    alerts: int = 0
    watchlist_symbols: int = 0
    knowledge_documents: int = 0
    knowledge_indexed: bool = False
    telegram_instructions: int = 0


def seed_guest_sandbox(
    session: Session,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    now: datetime,
) -> GuestSeedReport:
    """Fill the sandbox with synthetic data. Flushes; the caller commits."""
    ctx = SeedContext(session, settings, organization_id=organization_id, user_id=user_id, now=now)
    handles = seed_strategies(ctx)
    seed_settings(ctx)
    bot = seed_bot_trades(ctx, handles)
    hand = seed_hand_trades(ctx, handles)
    ratings, answered = seed_sfp_ratings(ctx, bot)
    telegram = seed_telegram_instructions(ctx)
    content = seed_content(ctx, handles)
    report = GuestSeedReport(
        journal_trades=len(bot) + sum(hand.values()),
        bot_trades=len(bot),
        demo_trades=hand["demo"],
        paper_trades=hand["paper"],
        real_money_trades=hand["real_money"],
        strategies=len(handles),
        strategy_versions=sum(len(h.version_ids) for h in handles.values()),
        sfp_ratings=ratings,
        sfp_ratings_answered=answered,
        journal_entries=content.journal_entries,
        memory_notes=content.memory_notes,
        lessons=content.lessons,
        alerts=content.alerts,
        watchlist_symbols=5,
        knowledge_documents=content.knowledge_documents,
        knowledge_indexed=content.knowledge_indexed,
        telegram_instructions=telegram,
    )
    logger.info("guest_sandbox_seeded", organization_id=str(organization_id), **_counts(report))
    return report


def _counts(report: GuestSeedReport) -> dict[str, int | bool]:
    return {name: getattr(report, name) for name in report.__slots__}
