"""Durable instruction rows. A row's id is reserved by the update replay ledger
(``replay.py``). The bot/update constraint also guards inserts after ledger pruning.

Each method opens and commits its own short session; none holds a lock across
venue or Telegram IO.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_trade_instructions import (
    OPEN_STATES,
    STATE_ARMED,
    STATE_RECEIVED,
    STATE_TRIGGERED,
    UPDATE_UNIQUE_CONSTRAINT,
    TelegramTradeInstructionRow,
)
from app.telegram_trade_instructions.messages import InstructionView

_MAX_RAW_TEXT = 4096
# Alert rows (kind ``alert``) have their own module (``alert_store``); the trade
# paths here (list, cancel, expiry, resume, venue reconcile) never see them.
_TRADE_ROW = or_(
    TelegramTradeInstructionRow.kind.is_(None), TelegramTradeInstructionRow.kind != "alert"
)


@dataclass(frozen=True, slots=True)
class ArmedRow:
    """What is needed to resume watching an armed level instruction after a restart."""

    instruction_id: UUID
    parsed: dict[str, Any] | None
    plan: dict[str, Any] | None
    trigger_direction: str | None
    expires_at: datetime
    armed_at: datetime | None
    risk_usd: Decimal | None
    venue_algo_id: str | None
    execution_command_id: UUID | None = None
    received_at: datetime | None = None

    @property
    def on_venue(self) -> bool:
        """Rests on BloFin as a trigger order (Option 2): never watched by the bot."""

        return bool(self.venue_algo_id) or (self.plan or {}).get("route") == "venue"


class InstructionStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory

    def claim_update(
        self,
        *,
        instruction_id: UUID,
        organization_id: UUID,
        user_id: UUID,
        bot_id: str,
        update_id: int,
        message_id: str | None,
        received_at: datetime,
        raw_text: str,
        parser: str = "grammar",
    ) -> UUID | None:
        """Insert under the reserved id. Return ``None`` if the reservation or bot/update
        pair already has an instruction."""

        row = TelegramTradeInstructionRow(
            id=instruction_id,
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
            except IntegrityError as exc:
                session.rollback()
                constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
                if constraint in {"pk_telegram_trade_instructions", UPDATE_UNIQUE_CONSTRAINT}:
                    return None
                # SQLite reports the columns of the violated constraint.
                if str(exc.orig) in {
                    "UNIQUE constraint failed: telegram_trade_instructions.id",
                    "UNIQUE constraint failed: telegram_trade_instructions.bot_id, "
                    "telegram_trade_instructions.telegram_update_id",
                }:
                    return None
                raise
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
        unexpired_at: datetime | None = None,
        received_after: datetime | None = None,
    ) -> bool:
        """Compare-and-set the state; False when the row was not in ``from_states``
        (or, with ``unexpired_at``, had expired by then; with ``received_after``, was
        received at or before it: a kill switch release). One UPDATE: Postgres takes the
        row lock, so two racing transitions cannot both succeed."""

        values: dict[str, Any] = {"state": to_state, "updated_at": at}
        if reason is not None:
            values["reason"] = reason[:80]
        if finished:
            values["finished_at"] = at
        conditions = [
            TelegramTradeInstructionRow.id == instruction_id,
            TelegramTradeInstructionRow.organization_id == organization_id,
            TelegramTradeInstructionRow.state.in_(tuple(from_states)),
        ]
        if unexpired_at is not None:
            conditions.append(TelegramTradeInstructionRow.expires_at > unexpired_at)
        if received_after is not None:
            conditions.append(TelegramTradeInstructionRow.received_at > received_after)
        with self._factory() as session:
            result = session.execute(
                update(TelegramTradeInstructionRow).where(*conditions).values(**values)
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
            _TRADE_ROW,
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

    def armed_rows(
        self, organization_id: UUID, *, now: datetime, limit: int = 100
    ) -> list[ArmedRow]:
        """Armed, unexpired instructions of this organization (to resume watching)."""

        query = (
            select(TelegramTradeInstructionRow)
            .where(
                TelegramTradeInstructionRow.organization_id == organization_id,
                TelegramTradeInstructionRow.state == STATE_ARMED,
                TelegramTradeInstructionRow.expires_at > now,
                _TRADE_ROW,
            )
            .order_by(TelegramTradeInstructionRow.received_at)
            .limit(limit)
        )
        with self._factory() as session:
            return [
                ArmedRow(
                    instruction_id=row.id,
                    parsed=row.parsed,
                    plan=row.plan,
                    trigger_direction=row.trigger_direction,
                    expires_at=row.expires_at,
                    armed_at=row.armed_at,
                    risk_usd=row.risk_usd,
                    venue_algo_id=row.venue_algo_id,
                    execution_command_id=row.execution_command_id,
                    received_at=row.received_at,
                )
                for row in session.scalars(query)
                if row.expires_at is not None
            ]

    def stale_triggered(
        self,
        organization_id: UUID,
        *,
        before: datetime,
        after: tuple[datetime, UUID] | None = None,
        limit: int = 20,
    ) -> list[tuple[UUID, datetime]]:
        """Rows left ``triggered`` since before ``before``, oldest first, one page after
        ``after`` (updated_at, id), so rows still pending cannot starve newer ones."""

        row = TelegramTradeInstructionRow
        query = select(row.id, row.updated_at).where(
            row.organization_id == organization_id,
            row.state == STATE_TRIGGERED,
            row.updated_at <= before,
        )
        if after is not None:
            query = query.where(
                or_(
                    row.updated_at > after[0],
                    and_(row.updated_at == after[0], row.id > after[1]),
                )
            )
        query = query.order_by(row.updated_at, row.id).limit(limit)
        with self._factory() as session:
            return [(identity, updated) for identity, updated in session.execute(query)]

    def due_expired(self, *, now: datetime, limit: int = 50) -> list[tuple[UUID, UUID]]:
        """(instruction id, organization id) of open rows whose expiry has passed."""

        with self._factory() as session:
            rows = session.execute(
                select(TelegramTradeInstructionRow.id, TelegramTradeInstructionRow.organization_id)
                .where(
                    TelegramTradeInstructionRow.state.in_(OPEN_STATES),
                    TelegramTradeInstructionRow.expires_at <= now,
                    _TRADE_ROW,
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
        route=(row.plan or {}).get("route") or ("venue" if row.venue_algo_id else None),
        execution_command_id=row.execution_command_id,
    )
