"""Per-chat conversation memory: the last turns and one pending clarification.

``Pending`` is a partly built intent waiting for the owner's answer ("Long ETH
now, where should the stop go?"). It expires after ``PENDING_TTL`` and is dropped
when the owner starts something else. The store also keeps the last update id
handled so a re-delivered update is a no-op. Short on purpose: ten turns, each
cut to a few hundred characters.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_conversation import TelegramConversationStateRow

MAX_TURNS = 10
PENDING_TTL = timedelta(minutes=15)
_MAX_TURN_CHARS = 400


@dataclass(frozen=True, slots=True)
class Turn:
    role: str  # "owner" | "bot"
    text: str
    at: str  # ISO UTC

    def to_json(self) -> dict[str, str]:
        return {"role": self.role, "text": self.text[:_MAX_TURN_CHARS], "at": self.at}


@dataclass(frozen=True, slots=True)
class Pending:
    """An intent waiting for one more answer. ``args`` is what was understood so far;
    ``source_text`` is the owner's words it was built from (prices and words in it
    stay valid for the follow-up)."""

    intent: str
    args: dict[str, Any]
    source_text: str
    question: str
    expires_at: datetime

    def to_json(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "args": self.args,
            "source_text": self.source_text[:_MAX_TURN_CHARS],
            "question": self.question[:_MAX_TURN_CHARS],
        }


@dataclass(slots=True)
class ConversationState:
    turns: list[Turn] = field(default_factory=list)
    pending: Pending | None = None
    last_update_id: int = 0

    def remember(self, role: str, text: str, at: datetime) -> None:
        self.turns.append(Turn(role, text[:_MAX_TURN_CHARS], at.isoformat()))
        del self.turns[:-MAX_TURNS]


class ConversationStore(Protocol):
    def claim(self, update_id: int) -> bool:
        """True the first time this update id is seen (ids only grow); False for a replay."""
        ...

    def load(self, now: datetime) -> ConversationState:
        """The state with an expired pending clarification dropped."""
        ...

    def save(self, state: ConversationState, now: datetime) -> None: ...


class InMemoryConversationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = ConversationState()
        self._expires: datetime | None = None

    def claim(self, update_id: int) -> bool:
        with self._lock:
            if update_id <= self._state.last_update_id:
                return False
            self._state.last_update_id = update_id
            return True

    def load(self, now: datetime) -> ConversationState:
        with self._lock:
            state = self._state
            if state.pending is not None and state.pending.expires_at <= now:
                state.pending = None
            return ConversationState(
                turns=list(state.turns), pending=state.pending, last_update_id=state.last_update_id
            )

    def save(self, state: ConversationState, now: datetime) -> None:
        with self._lock:
            self._state = ConversationState(
                turns=list(state.turns[-MAX_TURNS:]),
                pending=state.pending,
                last_update_id=max(state.last_update_id, self._state.last_update_id),
            )


class DbConversationStore:
    """One ``telegram_conversation_state`` row per bound chat."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        organization_id: UUID,
        bot_id: str,
        chat_id: str,
    ) -> None:
        self._factory = session_factory
        self._organization_id = organization_id
        self._bot_id = bot_id
        self._chat_id = chat_id

    def _row(self, session: Session) -> TelegramConversationStateRow:
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError

        query = select(TelegramConversationStateRow).where(
            TelegramConversationStateRow.bot_id == self._bot_id,
            TelegramConversationStateRow.chat_id == self._chat_id,
        )
        row = session.scalar(query)
        if row is not None:
            return row
        row = TelegramConversationStateRow(
            organization_id=self._organization_id,
            bot_id=self._bot_id,
            chat_id=self._chat_id,
            last_update_id=0,
            turns=[],
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError:  # another replica created it first
            session.rollback()
            existing = session.scalar(query)
            assert existing is not None
            return existing
        return row

    def claim(self, update_id: int) -> bool:
        with self._factory() as session:
            row = self._row(session)
            result = session.execute(
                update(TelegramConversationStateRow)
                .where(
                    TelegramConversationStateRow.id == row.id,
                    TelegramConversationStateRow.last_update_id < update_id,
                )
                .values(last_update_id=update_id)
            )
            session.commit()
            return bool(result.rowcount)  # type: ignore[attr-defined]

    def load(self, now: datetime) -> ConversationState:
        with self._factory() as session:
            row = self._row(session)
            turns = [
                Turn(str(t.get("role", "")), str(t.get("text", "")), str(t.get("at", "")))
                for t in (row.turns or [])
                if isinstance(t, dict)
            ]
            pending = None
            expires = row.pending_expires_at
            if row.pending and expires is not None:
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=now.tzinfo)
                if expires > now:
                    data = row.pending
                    pending = Pending(
                        intent=str(data.get("intent", "")),
                        args=dict(data.get("args") or {}),
                        source_text=str(data.get("source_text", "")),
                        question=str(data.get("question", "")),
                        expires_at=expires,
                    )
            return ConversationState(
                turns=turns[-MAX_TURNS:], pending=pending, last_update_id=row.last_update_id
            )

    def save(self, state: ConversationState, now: datetime) -> None:
        with self._factory() as session:
            row = self._row(session)
            row.turns = [t.to_json() for t in state.turns[-MAX_TURNS:]]
            row.pending = None if state.pending is None else state.pending.to_json()
            row.pending_expires_at = None if state.pending is None else state.pending.expires_at
            session.commit()
