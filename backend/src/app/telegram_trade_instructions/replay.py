"""Claim an owner Telegram update once, before any effect.

Both message paths (the conversational router and the legacy instruction handler)
claim ``(bot_id, chat_id, update_id)`` here first. A duplicate gets no claim and
causes no reply, model call, instruction row or order. The claim is committed on its
own before anything else runs, so a crash after it means the update is not handled
again (at most once). The ledger survives the fresh-start purge; it is pruned by age
only (``REPLAY_RETENTION``), by the leased Telegram runtime, whatever the
conversation flag says.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import delete, select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_update_replay import TelegramUpdateReplayRow

REPLAY_RETENTION = timedelta(days=7)
PRUNE_BATCH = 5000


@dataclass(frozen=True, slots=True)
class ReplayClaim:
    """Proof that this process owns one update. ``instruction_id`` is the id reserved for
    the instruction row the update may create (server-generated, never reused)."""

    bot_id: str
    chat_id: str
    update_id: int
    instruction_id: UUID


class ReplayLedger(Protocol):
    def claim(self, *, bot_id: str, chat_id: str, update_id: int) -> ReplayClaim | None:
        """The claim the first time this update is seen; None for a replay."""
        ...

    def prune(self, *, older_than: datetime, limit: int = PRUNE_BATCH) -> int:
        """Delete claims made before ``older_than`` (at most ``limit``). Returns how many."""
        ...


class DbReplayLedger:
    """``telegram_update_replay_ledger``: ``INSERT ... ON CONFLICT DO NOTHING``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory

    def claim(self, *, bot_id: str, chat_id: str, update_id: int) -> ReplayClaim | None:
        reserved = uuid4()
        values = {
            "bot_id": bot_id,
            "chat_id": chat_id,
            "update_id": update_id,
            "instruction_id": reserved,
        }
        with self._factory() as session:
            if session.get_bind().dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert  # type: ignore[assignment]
            statement = (
                insert(TelegramUpdateReplayRow)
                .values(**values)
                .on_conflict_do_nothing(index_elements=["bot_id", "chat_id", "update_id"])
                .returning(TelegramUpdateReplayRow.instruction_id)
            )
            # Any other database error propagates: nothing has run yet.
            won = session.execute(statement).scalar_one_or_none()
            session.commit()
        if won is None:
            return None
        return ReplayClaim(bot_id, chat_id, update_id, won)

    def prune(self, *, older_than: datetime, limit: int = PRUNE_BATCH) -> int:
        row = TelegramUpdateReplayRow
        key = tuple_(row.bot_id, row.chat_id, row.update_id)
        due = select(row.bot_id, row.chat_id, row.update_id).where(row.claimed_at < older_than)
        with self._factory() as session:
            result = session.execute(delete(row).where(key.in_(due.limit(limit))))
            session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    def claimed(self, *, bot_id: str, chat_id: str, update_id: int) -> UUID | None:
        """The reserved instruction id of a claim, or None (tests and diagnostics)."""

        with self._factory() as session:
            row = session.get(TelegramUpdateReplayRow, (bot_id, chat_id, update_id))
            return None if row is None else row.instruction_id


class InMemoryReplayLedger:
    """Same key, reservation and age rules, for tests and harnesses."""

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._rows: dict[tuple[str, str, int], tuple[UUID, datetime]] = {}

    def claim(self, *, bot_id: str, chat_id: str, update_id: int) -> ReplayClaim | None:
        key = (bot_id, chat_id, update_id)
        with self._lock:
            if key in self._rows:
                return None
            reserved = uuid4()
            self._rows[key] = (reserved, self._clock())
            return ReplayClaim(bot_id, chat_id, update_id, reserved)

    def prune(self, *, older_than: datetime, limit: int = PRUNE_BATCH) -> int:
        with self._lock:
            due = [k for k, (_, at) in self._rows.items() if at < older_than][:limit]
            for key in due:
                del self._rows[key]
            return len(due)

    def claimed(self, *, bot_id: str, chat_id: str, update_id: int) -> UUID | None:
        with self._lock:
            row = self._rows.get((bot_id, chat_id, update_id))
            return None if row is None else row[0]


def prune_replay_ledger(ledger: ReplayLedger, *, now: datetime) -> int:
    """Age-only housekeeping: drop claims older than ``REPLAY_RETENTION``."""

    return ledger.prune(older_than=now - REPLAY_RETENTION)
