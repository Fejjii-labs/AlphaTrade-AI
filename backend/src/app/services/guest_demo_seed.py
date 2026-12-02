"""Synthetic data for a guest demo sandbox (placeholder: replaced by the full seeder)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.config import Settings


@dataclass(frozen=True, slots=True)
class GuestSeedReport:
    journal_trades: int = 0
    knowledge_indexed: bool = False


def seed_guest_sandbox(
    session: Session,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    now: datetime,
) -> GuestSeedReport:
    del session, settings, organization_id, user_id, now
    return GuestSeedReport()
