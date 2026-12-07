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

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_conversation import TelegramConversationStateRow

MAX_TURNS = 10
RECENT_UPDATE_IDS = 200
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
    # Numbers (and "swing") the BOT offered in ``question``, written by code only: the
    # model never sees them and never writes them. They count only when the owner's
    # next message is a plain yes (``wording.is_affirmative``).
    offered: tuple[str, ...] = ()
    # ``question`` is "Do you want me to place it?" and ``args`` was built by code.
    confirm: bool = False
    # The question stopped a multi-step message: the owner's words for ALL its steps stay in
    # play (``source_text``), whichever step the model finishes next.
    multi: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "args": self.args,
            "source_text": self.source_text[:_MAX_TURN_CHARS],
            "question": self.question[:_MAX_TURN_CHARS],
            "offered": list(self.offered),
            "confirm": self.confirm,
            "multi": self.multi,
        }


@dataclass(slots=True)
class ConversationState:
    turns: list[Turn] = field(default_factory=list)
    pending: Pending | None = None
    last_update_id: int = 0
    recent_update_ids: list[int] = field(default_factory=list)

    def remember(self, role: str, text: str, at: datetime) -> None:
        self.turns.append(Turn(role, text[:_MAX_TURN_CHARS], at.isoformat()))
        del self.turns[:-MAX_TURNS]


class ConversationStore(Protocol):
    def claim(self, update_id: int) -> bool:
        """True the first time this update id is seen; False for a replay. A window of
        recent ids is kept (ids need not arrive in order)."""
        ...

    def load(self, now: datetime) -> ConversationState:
        """The state with an expired pending clarification dropped."""
        ...

    def save(self, state: ConversationState, now: datetime) -> None: ...


def _is_replay(recent: list[int], update_id: int) -> bool:
    """Only an exact match in the window is a replay (Telegram may restart ids lower
    after a long idle; a lower id must not silence every later message)."""

    return update_id in recent


def _with_id(recent: list[int], update_id: int) -> list[int]:
    return sorted([*recent, update_id])[-RECENT_UPDATE_IDS:]


class InMemoryConversationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = ConversationState()
        self._expires: datetime | None = None

    def claim(self, update_id: int) -> bool:
        with self._lock:
            if _is_replay(self._state.recent_update_ids, update_id):
                return False
            self._state.recent_update_ids = _with_id(self._state.recent_update_ids, update_id)
            self._state.last_update_id = max(self._state.last_update_id, update_id)
            return True

    def load(self, now: datetime) -> ConversationState:
        with self._lock:
            state = self._state
            if state.pending is not None and state.pending.expires_at <= now:
                state.pending = None
            return ConversationState(
                turns=list(state.turns),
                pending=state.pending,
                last_update_id=state.last_update_id,
                recent_update_ids=list(state.recent_update_ids),
            )

    def save(self, state: ConversationState, now: datetime) -> None:
        with self._lock:
            self._state = ConversationState(
                turns=list(state.turns[-MAX_TURNS:]),
                pending=state.pending,
                last_update_id=max(state.last_update_id, self._state.last_update_id),
                recent_update_ids=list(self._state.recent_update_ids),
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
            recent_update_ids=[],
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
            # Lock the row so two replicas cannot both claim the same update id.
            locked = session.scalar(
                select(TelegramConversationStateRow)
                .where(TelegramConversationStateRow.id == row.id)
                .with_for_update()
            )
            assert locked is not None
            recent = [int(i) for i in (locked.recent_update_ids or [])]
            if _is_replay(recent, update_id):
                session.rollback()
                return False
            locked.recent_update_ids = _with_id(recent, update_id)
            locked.last_update_id = max(locked.last_update_id, update_id)
            session.commit()
            return True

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
                        offered=tuple(str(v) for v in (data.get("offered") or [])),
                        confirm=bool(data.get("confirm", False)),
                        multi=bool(data.get("multi", False)),
                    )
            return ConversationState(
                turns=turns[-MAX_TURNS:],
                pending=pending,
                last_update_id=row.last_update_id,
                recent_update_ids=[int(i) for i in (row.recent_update_ids or [])],
            )

    def save(self, state: ConversationState, now: datetime) -> None:
        with self._factory() as session:
            row = self._row(session)
            row.turns = [t.to_json() for t in state.turns[-MAX_TURNS:]]
            row.pending = None if state.pending is None else state.pending.to_json()
            row.pending_expires_at = None if state.pending is None else state.pending.expires_at
            session.commit()
