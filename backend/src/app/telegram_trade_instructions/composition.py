"""Build the trade-instruction handler for the bound owner chat, or nothing.

Off unless ``TELEGRAM_TRADE_INSTRUCTIONS_ENABLED`` is true. An executor (the only
path to an order) is attached only when :func:`execution_refusal` passes: paper
execution mode, real trading off, ``paper_exchange_demo`` on the allowlisted
BloFin DEMO host with demo credentials, and the governed demo account pinned.
This PR wires no executor, so the handler answers and arms nothing.
"""

from __future__ import annotations

from urllib.parse import urlsplit
from uuid import UUID

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import ExchangeMode, ExecutionMode, Settings
from app.core.exchange_safety import BLOFIN_PRODUCTION_HOSTS, is_allowlisted_demo_host
from app.telegram_trade_instructions.inbound import (
    BotApiReplier,
    InstructionExecutor,
    InstructionRecipient,
    TradeInstructionInbound,
)
from app.telegram_trade_instructions.store import InstructionStore

logger = structlog.get_logger(__name__)


def execution_refusal(settings: Settings) -> str | None:
    """Why no instruction may reach an order path, or None (BloFin DEMO only)."""

    if not settings.telegram_trade_instructions_enabled:
        return "feature_disabled"
    if settings.execution_mode is not ExecutionMode.PAPER:
        return "execution_mode_refused"
    if settings.enable_real_trading or settings.real_trading_enabled:
        return "real_trading_refused"
    if settings.exchange_mode is not ExchangeMode.PAPER_EXCHANGE_DEMO:
        return "exchange_mode_not_demo"
    rest_url = settings.blofin_demo_rest_base_url.strip()
    host = (urlsplit(rest_url).hostname or "").lower()
    if host in BLOFIN_PRODUCTION_HOSTS or not is_allowlisted_demo_host(rest_url):
        return "blofin_host_not_demo"
    if not settings.blofin_demo_enabled or not settings.blofin_demo_configured:
        return "blofin_demo_not_configured"
    if not (
        settings.governed_blofin_demo_organization_id
        and settings.governed_blofin_demo_user_id
        and settings.governed_blofin_demo_account_id
    ):
        return "governed_demo_account_unpinned"
    return None


def build_trade_instruction_inbound(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: UUID,
    user_id: UUID,
    bot_id: str,
    chat_id: str,
    executor: InstructionExecutor | None = None,
) -> TradeInstructionInbound | None:
    if not settings.telegram_trade_instructions_enabled:
        return None
    if not settings.telegram_bot_token.strip():
        logger.warning("telegram_instructions_no_bot_token")
        return None
    refusal = execution_refusal(settings)
    if executor is not None and refusal is not None:
        logger.warning("telegram_instructions_executor_refused", reason=refusal)
        executor = None
    if (
        executor is not None
        and str(organization_id) != settings.governed_blofin_demo_organization_id
    ):
        logger.warning("telegram_instructions_executor_refused", reason="organization_mismatch")
        executor = None
    return TradeInstructionInbound(
        settings=settings,
        store=InstructionStore(session_factory),
        replier=BotApiReplier(settings, chat_id=chat_id),
        recipient=InstructionRecipient(
            organization_id=organization_id, user_id=user_id, bot_id=bot_id, chat_id=chat_id
        ),
        executor=executor,
    )
