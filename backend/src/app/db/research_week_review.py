"""Research "Week review" storage: the owner's written conclusions, one row per week.

Only the text is stored. The week's trades, charts and "what if" numbers are recomputed from
the Journal and public candles when the page is opened (``services/week_review``). Conclusions
are never deleted by the app or by a retention policy.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

NOTE_MAX = 4000


class ResearchWeekNoteRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The owner's conclusions for one Monday-to-Sunday UTC week (``week_start`` is the Monday)."""

    __tablename__ = "research_week_notes"
    __table_args__ = (
        UniqueConstraint("organization_id", "week_start", name="uq_research_week_notes_org_week"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    text: Mapped[str] = mapped_column(String(NOTE_MAX), nullable=False, default="")
