"""Telegram order gate (audit TG4-01/TG4-04): stale, forwarded, edited, kill-switch-queued.

An order message (open, close, partial close, move stop, cancel) may act only when:

- Telegram's ``message.date`` is present and at most ``TELEGRAM_ORDER_MAX_AGE_SECONDS``
  before server UTC now (exactly the limit is allowed);
- the owner typed it: no forward marker and no ``edit_date``;
- it was sent after the latest kill switch release. The runtime stops polling while
  the switch is on, so Telegram keeps the owner's messages and hands them over after
  release; those must never run. The release time is the organization's
  ``kill_switch_states.deactivated_at`` or the moment the runtime saw its switch go
  off (that also covers a switch read that failed closed), whichever is later. A
  release that cannot be read refuses the order.

A refusal carries a reason code (logged) and a plain reply. Nothing else is decided here.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

_RESEND = "Send it again if you still want it."


@dataclass(frozen=True, slots=True)
class OrderRefusal:
    reason: str
    text: str
    age_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class OrderCheck:
    """The verdict for one message: ``refusal`` None means an order in it may run.
    ``released_at`` is the latest kill switch release (a pending question asked before
    it is dropped)."""

    refusal: OrderRefusal | None = None
    released_at: datetime | None = None


def check_order_message(
    *,
    sent_at_epoch: int | None,
    forwarded: bool,
    edited: bool,
    now: datetime,
    max_age_seconds: int,
    released_at: datetime | None,
    release_unverified: bool = False,
) -> OrderRefusal | None:
    """Why an order in this message must not run, or None."""

    if edited:
        return OrderRefusal(
            "order_edited",
            "I don't act on edited messages, so nothing was done. "
            "Send the order again as a new message.",
        )
    if forwarded:
        return OrderRefusal(
            "order_forwarded",
            "I don't act on forwarded messages, so nothing was done. "
            "Type the order yourself if you want it.",
        )
    if sent_at_epoch is None:
        return OrderRefusal(
            "order_date_missing",
            f"I couldn't tell when this message was sent, so nothing was done. {_RESEND}",
        )
    if release_unverified:
        return OrderRefusal(
            "kill_switch_release_unverified",
            "I couldn't check the kill switch just now, so nothing was done. "
            "Try again in a moment.",
        )
    age = int(now.timestamp()) - sent_at_epoch
    if released_at is not None and sent_at_epoch < released_at.timestamp():
        return OrderRefusal(
            "order_before_kill_switch_release",
            "This order was sent before the kill switch was last turned off, so nothing "
            f"was done. {_RESEND}",
            age_seconds=age,
        )
    if age > max_age_seconds:
        return OrderRefusal(
            "order_stale",
            f"This order is {_age_words(age)} old (the limit is {max_age_seconds} seconds), "
            f"so nothing was done. {_RESEND}",
            age_seconds=age,
        )
    return None


def _age_words(seconds: int) -> str:
    if seconds < 120:
        return f"{seconds} seconds"
    if seconds < 7200:
        return f"{seconds // 60} minutes"
    return f"{seconds // 3600} hours"


class KillSwitchReleases:
    """The latest kill switch release: the database reader's answer or what the runtime
    observed, whichever is later. ``latest`` raises when the reader fails (callers
    refuse the order)."""

    def __init__(self, read: Callable[[], datetime | None] | None = None) -> None:
        self._read = read
        self._lock = threading.Lock()
        self._observed: datetime | None = None

    def note_release(self, at: datetime) -> None:
        with self._lock:
            if self._observed is None or at > self._observed:
                self._observed = at

    def latest(self) -> datetime | None:
        stored = _aware(self._read()) if self._read is not None else None
        with self._lock:
            observed = self._observed
        found = [stamp for stamp in (stored, observed) if stamp is not None]
        return max(found) if found else None


def db_release_reader(
    session_factory: sessionmaker[Session], organization_ids: Iterable[UUID]
) -> Callable[[], datetime | None]:
    """Latest ``deactivated_at`` of these organizations' kill switches (one read)."""

    from app.db.models import KillSwitchState

    ids = tuple(dict.fromkeys(organization_ids))

    def read() -> datetime | None:
        with session_factory() as session:
            return session.scalar(
                select(func.max(KillSwitchState.deactivated_at)).where(
                    KillSwitchState.organization_id.in_(ids)
                )
            )

    return read


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)
