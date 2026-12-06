"""Durable instruction rows. Idempotency is the unique (bot, update id) row.

Each method opens and commits its own short session; none holds a lock across
venue or Telegram IO.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_trade_instructions import (
    OPEN_STATES,
    STATE_RECEIVED,
    TelegramTradeInstructionRow,
)
from app.telegram_trade_instructions.messages import InstructionView

_MAX_RAW_TEXT = 4096


class InstructionStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory

    def claim_update(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        bot_id: str,
        update_id: int,
        message_id: str | None,
        received_at: datetime,
        raw_text: str,
        parser: str = "grammar",
    ) -> UUID | None:
        """Insert the row for this update; ``None`` when it was already claimed (replay)."""

        row = TelegramTradeInstructionRow(
            organization_id=organization_id,
            user_id=user_id,
            bot_id=bot_id,
            telegram_update_id=update_id,
            telegram_message_id=message_id,
            received_at=received_at,
            raw_text=raw_text[:_MAX_RAW_TEXT],
            parser=parser,
            outcome="pending",
            state=STATE_RECEIVED,
            latency_ms={},
        )
        with self._factory() as session:
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                # Only the unique (bot, update) row is a replay; any other
                # constraint failure is a real error and must not be hidden.
                replay = session.scalar(
                    select(TelegramTradeInstructionRow.id).where(
                        TelegramTradeInstructionRow.bot_id == bot_id,
                        TelegramTradeInstructionRow.telegram_update_id == update_id,
                    )
                )
                if replay is None:
                    raise
                return None
            return row.id

    def record(self, instruction_id: UUID, **fields: Any) -> None:
        """Set result fields on a row this handler just claimed."""

        with self._factory() as session:
            session.execute(
                update(TelegramTradeInstructionRow)
                .where(TelegramTradeInstructionRow.id == instruction_id)
                .values(**fields)
            )
            session.commit()

    def transition(
        self,
        instruction_id: UUID,
        *,
        organization_id: UUID,
        from_states: Iterable[str],
        to_state: str,
        at: datetime,
        reason: str | None = None,
        finished: bool = False,
    ) -> bool:
        """Compare-and-set the state; False when the row was not in ``from_states``."""

        values: dict[str, Any] = {"state": to_state, "updated_at": at}
        if reason is not None:
            values["reason"] = reason[:80]
        if finished:
            values["finished_at"] = at
        with self._factory() as session:
            result = session.execute(
                update(TelegramTradeInstructionRow)
                .where(
                    TelegramTradeInstructionRow.id == instruction_id,
                    TelegramTradeInstructionRow.organization_id == organization_id,
                    TelegramTradeInstructionRow.state.in_(tuple(from_states)),
                )
                .values(**values)
            )
            session.commit()
            return bool(getattr(result, "rowcount", 0))

    def add_latency(self, instruction_id: UUID, stages: dict[str, int]) -> None:
        with self._factory() as session:
            row = session.get(TelegramTradeInstructionRow, instruction_id, with_for_update=True)
            if row is None:
                return
            row.latency_ms = {**(row.latency_ms or {}), **stages}
            session.commit()

    def open_views(
        self, organization_id: UUID, *, coin: str | None = None
    ) -> list[InstructionView]:
        query = select(TelegramTradeInstructionRow).where(
            TelegramTradeInstructionRow.organization_id == organization_id,
            TelegramTradeInstructionRow.state.in_(OPEN_STATES),
        )
        if coin is not None:
            query = query.where(TelegramTradeInstructionRow.coin == coin)
        query = query.order_by(TelegramTradeInstructionRow.received_at)
        with self._factory() as session:
            return [_view(row) for row in session.scalars(query)]

    def view(self, instruction_id: UUID, *, organization_id: UUID) -> InstructionView | None:
        with self._factory() as session:
            row = session.get(TelegramTradeInstructionRow, instruction_id)
            if row is None or row.organization_id != organization_id or row.stop is None:
                return None
            return _view(row)

    def due_expired(self, *, now: datetime, limit: int = 50) -> list[tuple[UUID, UUID]]:
        """(instruction id, organization id) of open rows whose expiry has passed."""

        with self._factory() as session:
            rows = session.execute(
                select(TelegramTradeInstructionRow.id, TelegramTradeInstructionRow.organization_id)
                .where(
                    TelegramTradeInstructionRow.state.in_(OPEN_STATES),
                    TelegramTradeInstructionRow.expires_at <= now,
                )
                .order_by(TelegramTradeInstructionRow.expires_at)
                .limit(limit)
            ).all()
            return [(row[0], row[1]) for row in rows]


def _view(row: TelegramTradeInstructionRow) -> InstructionView:
    assert row.stop is not None and row.expires_at is not None
    return InstructionView(
        instruction_id=row.id,
        coin=row.coin or "?",
        side=row.side or "?",
        kind=row.kind or "?",
        level=row.level,
        stop=Decimal(row.stop),
        trigger_direction=row.trigger_direction,
        expires_at=row.expires_at,
        state=row.state,
    )
