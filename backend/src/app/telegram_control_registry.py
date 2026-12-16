"""Telegram command handlers offered each bound-chat update before trade instructions.

Plan: docs/plans/2026-12-07-telegram-control-gate.md, section 5. Each feature adds its
handler here (one entry), behind its own flag. A handler implements
``claims_message(text) -> bool``, ``handle_message(update_id=, message_id=, text=,
sent_at_epoch=) -> bool``, ``is_callback(data) -> bool`` and
``handle_callback(message_id=, callback_query_id=, data=)``. The controller runs the
agent's sender checks (binding, rate limit, replay receipt) before any of them, and a
handler that does not claim an update leaves it to the next one and then the agent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings

if TYPE_CHECKING:
    from app.telegram_trade_control.service import TradeControlService


class TelegramCommandHandler(Protocol):
    def claims_message(self, text: str) -> bool: ...

    def is_callback(self, data: str | None) -> bool: ...

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        sent_at_epoch: int | None = None,
    ) -> bool: ...

    def handle_callback(
        self, *, message_id: str | None, callback_query_id: str, data: str
    ) -> None: ...


def build_trade_control_service(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: UUID,
    user_id: UUID,
) -> TradeControlService | None:
    """The close / move-stop service (``TELEGRAM_TRADE_CONTROL_ENABLED``), or None. One
    instance serves the exact commands and the conversation's typed intents."""

    if not (settings.telegram_trade_control_enabled and settings.telegram_bot_token.strip()):
        return None
    from app.telegram_trade_control.service import ControlRecipient, TradeControlService

    return TradeControlService(
        settings=settings,
        session_factory=session_factory,
        recipient=ControlRecipient(organization_id=organization_id, user_id=user_id),
    )


def build_command_handlers(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: UUID,
    user_id: UUID,
    bot_id: str,
    chat_id: str,
    trade_control: TradeControlService | None = None,
) -> list[TelegramCommandHandler]:
    handlers: list[TelegramCommandHandler] = []
    service = trade_control or build_trade_control_service(
        settings, session_factory, organization_id=organization_id, user_id=user_id
    )
    if service is not None:
        from app.telegram_trade_control.handler import TradeControlHandler
        from app.telegram_trade_instructions.inbound import BotApiReplier

        replier = BotApiReplier(settings, chat_id=chat_id)
        handlers.append(
            TradeControlHandler(
                service=service, send=lambda text: replier.send(text=text), bot_id=bot_id
            )
        )
    return handlers
