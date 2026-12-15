"""Typed references from a remembered chat turn to the trades it is about.

A turn stores ``trade_ids``: a list of ``{"kind": "journal_trade" | "telegram_instruction",
"id": "<uuid>"}``. ``[]`` means a verified independent turn (chit-chat with no trade
facts in play); a missing key is NOT ``[]``: it is a legacy turn that cannot be
verified and is never shown to the model again. References are written by server code
only (instruction rows, snapshot facts, trade-control results), never taken from
model output. They are checked against the database, in the owner's organization
(and, for instructions, the owner), every time the memory is read.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

RefKind = Literal["journal_trade", "telegram_instruction"]
KINDS: tuple[RefKind, ...] = ("journal_trade", "telegram_instruction")


@dataclass(frozen=True, slots=True, order=True)
class TradeRef:
    kind: RefKind
    id: UUID

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "id": str(self.id)}


def journal_trade(identity: UUID) -> TradeRef:
    return TradeRef("journal_trade", identity)


def instruction(identity: UUID) -> TradeRef:
    return TradeRef("telegram_instruction", identity)


def refs_to_json(refs: Iterable[TradeRef]) -> list[dict[str, str]]:
    return [ref.to_json() for ref in sorted(set(refs))]


def refs_from_json(raw: Any) -> tuple[TradeRef, ...] | None:
    """The references of a stored turn, or None when they are missing or malformed (the
    turn is then unverifiable; it never becomes ``[]``)."""

    if not isinstance(raw, list):
        return None
    refs: list[TradeRef] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("kind") not in KINDS:
            return None
        try:
            refs.append(TradeRef(item["kind"], UUID(str(item.get("id")))))
        except (TypeError, ValueError):
            return None
    return tuple(refs)


def existing_refs(
    session: Session,
    refs: Iterable[TradeRef],
    *,
    organization_id: UUID,
    user_id: UUID,
) -> set[TradeRef]:
    """The references whose rows exist in scope: a journal trade of the owner's
    organization, an instruction of the owner in that organization. A closed trade
    that still exists counts. One query per kind."""

    from app.db.models import JournalTrade
    from app.db.telegram_trade_instructions import TelegramTradeInstructionRow

    wanted = set(refs)
    found: set[TradeRef] = set()
    trades = [ref.id for ref in wanted if ref.kind == "journal_trade"]
    if trades:
        rows = session.scalars(
            select(JournalTrade.id).where(
                JournalTrade.id.in_(trades), JournalTrade.organization_id == organization_id
            )
        )
        found |= {journal_trade(identity) for identity in rows}
    instructions = [ref.id for ref in wanted if ref.kind == "telegram_instruction"]
    if instructions:
        row = TelegramTradeInstructionRow
        rows = session.scalars(
            select(row.id).where(
                row.id.in_(instructions),
                row.organization_id == organization_id,
                row.user_id == user_id,
            )
        )
        found |= {instruction(identity) for identity in rows}
    return found
