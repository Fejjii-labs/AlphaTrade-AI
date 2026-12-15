"""Per-chat conversation memory: the last turns and one pending clarification.

``Pending`` is a partly built intent waiting for the owner's answer ("Long ETH
now, where should the stop go?"). It expires after ``PENDING_TTL`` and is dropped
when the owner starts something else. Short on purpose: ten turns, each cut to a
few hundred characters.

Replays are not handled here: the router claims every update in the durable replay
ledger first (``telegram_trade_instructions.replay``).

Concurrency (two updates handled at once by two replicas or threads):

- ``load`` returns the state with its ``revision``.
- ``save`` appends only the turns added while handling this update to the CURRENT
  persisted tail, under a row lock, and bumps the revision. Both turn pairs survive.
  A save whose loaded revision is stale still appends its turns but clears pending
  instead of writing a question based on stale history.
- ``consume_pending`` takes the pending clarification atomically, exactly once, before
  any effect that answers it; a second update answering the same question gets None.

References (``trade_refs``): each turn stores ``trade_ids``. On every read a turn whose
references no longer exist in the owner's scope, or a legacy turn without
``trade_ids``, is left out. The row records its owner (``user_id``): a chat re-linked
to another user never inherits the previous owner's turns or pending question.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_conversation import TelegramConversationStateRow
from app.telegram_conversation.trade_refs import (
    TradeRef,
    existing_refs,
    refs_from_json,
    refs_to_json,
)

MAX_TURNS = 10
PENDING_TTL = timedelta(minutes=15)
_MAX_TURN_CHARS = 400

RefResolver = Callable[[set[TradeRef]], set[TradeRef]]


@dataclass(frozen=True, slots=True)
class Turn:
    role: str  # "owner" | "bot"
    text: str
    at: str  # ISO UTC
    # None: legacy turn with no references recorded (unverifiable). (): independent.
    trade_ids: tuple[TradeRef, ...] | None = ()

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "role": self.role,
            "text": self.text[:_MAX_TURN_CHARS],
            "at": self.at,
        }
        if self.trade_ids is not None:
            data["trade_ids"] = refs_to_json(self.trade_ids)
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Turn:
        return cls(
            str(data.get("role", "")),
            str(data.get("text", "")),
            str(data.get("at", "")),
            refs_from_json(data.get("trade_ids")) if "trade_ids" in data else None,
        )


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

    @classmethod
    def from_json(cls, data: dict[str, Any], expires_at: datetime) -> Pending:
        return cls(
            intent=str(data.get("intent", "")),
            args=dict(data.get("args") or {}),
            source_text=str(data.get("source_text", "")),
            question=str(data.get("question", "")),
            expires_at=expires_at,
            offered=tuple(str(v) for v in (data.get("offered") or [])),
            confirm=bool(data.get("confirm", False)),
            multi=bool(data.get("multi", False)),
        )


@dataclass(slots=True)
class ConversationState:
    turns: list[Turn] = field(default_factory=list)
    pending: Pending | None = None
    revision: int = 0
    # Turns added while handling this update: ``save`` appends only these.
    added: list[Turn] = field(default_factory=list)

    def remember(
        self, role: str, text: str, at: datetime, trade_ids: Iterable[TradeRef] = ()
    ) -> None:
        turn = Turn(role, text[:_MAX_TURN_CHARS], at.isoformat(), tuple(sorted(set(trade_ids))))
        self.turns.append(turn)
        del self.turns[:-MAX_TURNS]
        self.added.append(turn)


class ConversationStore(Protocol):
    def load(self, now: datetime) -> ConversationState:
        """The verified turns, the unexpired pending clarification, and the revision."""
        ...

    def save(self, state: ConversationState, now: datetime) -> None:
        """Append ``state.added`` to the persisted tail; pending only if not stale."""
        ...

    def consume_pending(self, revision: int) -> int | None:
        """Take the pending clarification once: the new revision, or None when it was
        already taken or the memory changed since ``revision``."""
        ...


def _verified(turns: Iterable[Turn], resolve: RefResolver) -> list[Turn]:
    """Turns whose every reference still exists; legacy turns (no ``trade_ids``) dropped."""

    candidates = [t for t in turns if t.trade_ids is not None]
    wanted = {ref for t in candidates for ref in t.trade_ids or ()}
    found = resolve(wanted) if wanted else set()
    return [t for t in candidates if set(t.trade_ids or ()) <= found]


def _all_exist(refs: set[TradeRef]) -> set[TradeRef]:
    return refs


class InMemoryConversationStore:
    """The same contract under one mutex. ``resolver`` says which references exist
    (default: all of them)."""

    def __init__(self, resolver: RefResolver | None = None) -> None:
        self._lock = threading.Lock()
        self._resolve = resolver or _all_exist
        self._turns: list[Turn] = []
        self._pending: Pending | None = None
        self._version = 0

    def load(self, now: datetime) -> ConversationState:
        with self._lock:
            if self._pending is not None and self._pending.expires_at <= now:
                self._pending = None
            return ConversationState(
                turns=_verified(self._turns, self._resolve)[-MAX_TURNS:],
                pending=self._pending,
                revision=self._version,
            )

    def save(self, state: ConversationState, now: datetime) -> None:
        with self._lock:
            self._turns = [*self._turns, *state.added][-MAX_TURNS:]
            self._pending = state.pending if state.revision == self._version else None
            self._version += 1
            state.added.clear()

    def consume_pending(self, revision: int) -> int | None:
        with self._lock:
            if revision != self._version or self._pending is None:
                return None
            self._pending = None
            self._version += 1
            return self._version


class DbConversationStore:
    """One ``telegram_conversation_state`` row per bound chat, owned by one user."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        organization_id: UUID,
        user_id: UUID,
        bot_id: str,
        chat_id: str,
    ) -> None:
        self._factory = session_factory
        self._organization_id = organization_id
        self._user_id = user_id
        self._bot_id = bot_id
        self._chat_id = chat_id

    def _query(self) -> Select[tuple[TelegramConversationStateRow]]:
        return select(TelegramConversationStateRow).where(
            TelegramConversationStateRow.bot_id == self._bot_id,
            TelegramConversationStateRow.chat_id == self._chat_id,
        )

    def _locked_row(self, session: Session) -> TelegramConversationStateRow:
        """The chat's row, created if missing (conflict-safe), locked for this transaction."""

        if session.get_bind().dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert  # type: ignore[assignment]
        from uuid import uuid4

        session.execute(
            insert(TelegramConversationStateRow)
            .values(
                id=uuid4(),
                organization_id=self._organization_id,
                user_id=self._user_id,
                bot_id=self._bot_id,
                chat_id=self._chat_id,
                last_update_id=0,
                recent_update_ids=[],
                turns=[],
                version=0,
            )
            .on_conflict_do_nothing(index_elements=["bot_id", "chat_id"])
        )
        row = session.scalar(
            self._query().with_for_update().execution_options(populate_existing=True)
        )
        assert row is not None
        return row

    def _owned(self, row: TelegramConversationStateRow) -> bool:
        return row.user_id == self._user_id and row.organization_id == self._organization_id

    def load(self, now: datetime) -> ConversationState:
        with self._factory() as session:
            row = session.scalar(self._query())
            if row is None:
                return ConversationState()
            if not self._owned(row):
                # Another (or an unrecorded) owner: nothing of theirs is shown.
                return ConversationState(revision=row.version)
            turns = [Turn.from_json(t) for t in (row.turns or []) if isinstance(t, dict)]

            def resolve(refs: set[TradeRef]) -> set[TradeRef]:
                return existing_refs(
                    session, refs, organization_id=self._organization_id, user_id=self._user_id
                )

            pending = None
            expires = row.pending_expires_at
            if row.pending and expires is not None:
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=now.tzinfo)
                if expires > now:
                    pending = Pending.from_json(row.pending, expires)
            return ConversationState(
                turns=_verified(turns, resolve)[-MAX_TURNS:],
                pending=pending,
                revision=row.version,
            )

    def save(self, state: ConversationState, now: datetime) -> None:
        with self._factory() as session:
            row = self._locked_row(session)
            stale = row.version != state.revision
            persisted = list(row.turns or [])
            if not self._owned(row):
                # Re-linked chat: the previous owner's history and question are discarded.
                persisted, stale = [], True
                row.user_id = self._user_id
                row.organization_id = self._organization_id
            row.turns = [*persisted, *(t.to_json() for t in state.added)][-MAX_TURNS:]
            keep = None if stale else state.pending
            row.pending = None if keep is None else keep.to_json()
            row.pending_expires_at = None if keep is None else keep.expires_at
            row.version = row.version + 1
            session.commit()
        state.added.clear()

    def consume_pending(self, revision: int) -> int | None:
        with self._factory() as session:
            row = self._locked_row(session)
            if not self._owned(row) or row.version != revision or not row.pending:
                session.rollback()
                return None
            row.pending = None
            row.pending_expires_at = None
            row.version = row.version + 1
            version = row.version
            session.commit()
            return version
