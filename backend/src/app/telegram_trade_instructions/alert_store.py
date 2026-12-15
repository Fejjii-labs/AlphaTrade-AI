"""Alert rows: ``telegram_trade_instructions`` rows of kind ``alert``. Reads only;
writes go through ``InstructionStore.record`` / ``transition`` (compare-and-set)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.telegram_trade_instructions import STATE_ARMED, TelegramTradeInstructionRow
from app.schemas.telegram_instructions import TelegramAlertItem
from app.telegram_trade_instructions.alerts import KIND_ALERT, args_from_payload, watch_words

CARD_LIMIT = 20


@dataclass(frozen=True, slots=True)
class AlertRow:
    alert_id: UUID
    coin: str
    raw_text: str
    parsed: dict[str, Any] | None
    plan: dict[str, Any] | None
    state: str
    reason: str | None
    received_at: datetime
    armed_at: datetime | None
    expires_at: datetime | None


class AlertStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory

    def _rows(self, *conditions: Any, limit: int = 100) -> list[AlertRow]:
        row = TelegramTradeInstructionRow
        query = (
            select(row)
            .where(row.kind == KIND_ALERT, *conditions)
            .order_by(row.received_at, row.id)
            .limit(limit)
        )
        with self._factory() as session:
            return [_alert_row(item) for item in session.scalars(query)]

    def open_rows(self, organization_id: UUID, *, coin: str | None = None) -> list[AlertRow]:
        row = TelegramTradeInstructionRow
        conditions = [row.organization_id == organization_id, row.state == STATE_ARMED]
        if coin is not None:
            conditions.append(row.coin == coin)
        return self._rows(*conditions)

    def armed_rows(self, organization_id: UUID, *, now: datetime) -> list[AlertRow]:
        row = TelegramTradeInstructionRow
        return self._rows(
            row.organization_id == organization_id,
            row.state == STATE_ARMED,
            row.expires_at > now,
        )

    def due_expired(self, organization_id: UUID, *, now: datetime) -> list[AlertRow]:
        row = TelegramTradeInstructionRow
        return self._rows(
            row.organization_id == organization_id,
            row.state == STATE_ARMED,
            row.expires_at <= now,
            limit=50,
        )

    def get(self, alert_id: UUID, *, organization_id: UUID) -> AlertRow | None:
        with self._factory() as session:
            item = session.get(TelegramTradeInstructionRow, alert_id)
            if item is None or item.organization_id != organization_id or item.kind != KIND_ALERT:
                return None
            return _alert_row(item)


def _alert_row(item: TelegramTradeInstructionRow) -> AlertRow:
    return AlertRow(
        alert_id=item.id,
        coin=item.coin or "?",
        raw_text=item.raw_text,
        parsed=item.parsed,
        plan=item.plan,
        state=item.state,
        reason=item.reason,
        received_at=item.received_at,
        armed_at=item.armed_at,
        expires_at=item.expires_at,
    )


def alert_card_items(
    session: Session,
    organization_id: UUID,
    *,
    volume_timeframe: str = "5m",
    level_timeframe: str = "1h",
    now: datetime | None = None,
) -> list[TelegramAlertItem]:
    """Bot page card: the organization's alerts, open ones first."""

    row = TelegramTradeInstructionRow
    now = now or datetime.now(UTC)
    rows = session.scalars(
        select(row)
        .where(
            row.organization_id == organization_id,
            row.kind == KIND_ALERT,
            row.outcome == "instruction",
        )
        .order_by(row.received_at.desc())
        .limit(CARD_LIMIT)
    )
    items: list[TelegramAlertItem] = []
    for item in rows:
        try:
            args = args_from_payload(item.parsed)
        except ValueError:
            continue
        state = alert_card_state(item.state, item.reason)
        if state == "watching" and item.expires_at is not None and item.expires_at <= now:
            state = "expired"  # the sweep may not run (alerts off): never show it as watching
        if state is None:
            continue
        progress = (item.plan or {}).get("alert") or {}
        last = progress.get("last_sent_at")
        items.append(
            TelegramAlertItem(
                id=str(item.id),
                message=item.raw_text[:300],
                coin=args.coin,
                watch=watch_words(
                    args, volume_timeframe=volume_timeframe, level_timeframe=level_timeframe
                ),
                repeat=args.repeat,
                state=state,
                sent=int(progress.get("sent") or 0),
                last_sent_at=None if not last else datetime.fromisoformat(str(last)),
                last_message=str(progress.get("last_message") or "")[:500] or None,
                received_at=item.received_at,
                expires_at=item.expires_at,
            )
        )
    items.sort(key=lambda i: (i.state != "watching", -i.received_at.timestamp()))
    return items


def alert_card_state(
    state: str, reason: str | None
) -> Literal["watching", "sent", "expired", "cancelled", "failed"] | None:
    if state == STATE_ARMED:
        return "watching"
    if state == "closed" and reason == "alert_sent":
        return "sent"
    if state in {"expired", "cancelled", "failed"}:
        return cast(Literal["expired", "cancelled", "failed"], state)
    return None
