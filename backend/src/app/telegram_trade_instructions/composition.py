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
    from app.core.execution_credentials import (
        blofin_execution_authorized,
        governed_demo_worker_access_requested,
    )

    if not (
        governed_demo_worker_access_requested(settings) and blofin_execution_authorized(settings)
    ):
        return "governed_demo_worker_disarmed"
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
    build_executor: bool = False,
) -> TradeInstructionInbound | None:
    if not (
        settings.telegram_trade_instructions_enabled or settings.telegram_market_alerts_enabled
    ):
        return None
    if not settings.telegram_bot_token.strip():
        logger.warning("telegram_instructions_no_bot_token")
        return None
    refusal = execution_refusal(settings)
    if executor is None and build_executor and refusal is None:
        executor = build_governed_executor(settings, session_factory)
    if executor is not None and refusal is not None:
        logger.warning("telegram_instructions_executor_refused", reason=refusal)
        executor = None
    if (
        executor is not None
        and str(organization_id) != settings.governed_blofin_demo_organization_id
    ):
        logger.warning("telegram_instructions_executor_refused", reason="organization_mismatch")
        executor = None
    llm = None
    if settings.telegram_trade_llm_fallback_enabled:
        from app.telegram_trade_instructions.llm_fallback import (
            LlmInstructionReader,
            router_completer,
        )

        llm = LlmInstructionReader(
            settings,
            complete=router_completer(
                settings, session_factory, organization_id=organization_id, user_id=user_id
            ),
        )
    catalog = None
    if settings.telegram_trade_any_coin_enabled:
        from app.telegram_trade_instructions.coin_catalog import BloFinCoinCatalog

        catalog = BloFinCoinCatalog(ttl_seconds=settings.telegram_trade_coin_catalog_ttl_seconds)
    replier = BotApiReplier(settings, chat_id=chat_id)
    from app.telegram_trade_instructions.alert_hook import build_alert_hook

    inbound = TradeInstructionInbound(
        settings=settings,
        llm=llm,
        catalog=catalog,
        store=InstructionStore(session_factory),
        replier=replier,
        alerts=build_alert_hook(
            settings, session_factory, replier=replier, organization_id=organization_id
        ),
        recipient=InstructionRecipient(
            organization_id=organization_id, user_id=user_id, bot_id=bot_id, chat_id=chat_id
        ),
        executor=executor,
    )
    attach = getattr(executor, "attach_events", None)
    if callable(attach):
        attach(inbound.executor_event)
    attach_trigger = getattr(executor, "attach_trigger", None)
    if callable(attach_trigger):
        attach_trigger(inbound.try_trigger)
    return inbound


def build_governed_executor(
    settings: Settings, session_factory: sessionmaker[Session]
) -> InstructionExecutor:
    """The governed demo executor with its candle feed and condition monitor (started)."""

    from app.telegram_trade_instructions.executor import (
        GovernedDemoInstructionExecutor,
        governed_demo_provider_factory,
    )
    from app.telegram_trade_instructions.feed import BloFinCandleFeed
    from app.telegram_trade_instructions.monitor import ConditionMonitor

    executor = GovernedDemoInstructionExecutor(
        settings=settings,
        session_factory=session_factory,
        provider_factory=governed_demo_provider_factory(settings),
    )
    monitors: list[ConditionMonitor] = []
    market = None
    if settings.telegram_market_conditions_enabled:
        from app.telegram_trade_instructions.market_data import build_market_conditions_feed

        market = build_market_conditions_feed(settings)
    feed = BloFinCandleFeed(
        on_close=lambda *closed: monitors[0].on_candle_close(*closed),
        on_update=lambda *pushed: monitors[0].on_candle_update(*pushed),
    )
    monitor = ConditionMonitor(
        feed,
        on_met=executor.on_condition_met,
        on_skip=executor.on_condition_skipped,
        market=market,
        on_note=executor.on_condition_note,
    )
    monitors.append(monitor)
    executor.attach_monitor(monitor)
    if market is not None:
        # Exchange data for watched coins only; started and stopped with the feed.
        executor.attach_market(market)
        executor.attach_lifecycle(start=market.start, stop=market.stop)
    if settings.telegram_trade_fast_path_enabled:
        from app.services.demo_data_mode import demo_data_mode_enabled
        from app.telegram_trade_instructions.warm_state import WarmDemoState

        instruments = tuple(f"{coin.upper()}-USDT" for coin in settings.telegram_trade_coins)
        for instrument in instruments:
            feed.subscribe_book(instrument)
        # Its own provider and client: the warm reads never wait on the order
        # client's throttle, and the order client is kept warm separately.
        warm = WarmDemoState(
            provider_factory=governed_demo_provider_factory(settings),
            instruments=instruments,
            flat_per_instrument=demo_data_mode_enabled(settings),
            account_interval=settings.telegram_trade_warm_account_seconds,
            keep_warm=executor.keep_warm,
        )
        executor.attach_warm(warm, books=feed.order_book)
        executor.attach_lifecycle(start=warm.start, stop=warm.stop)
    # Not started here: this is built wherever a projection is (the Telegram
    # runtime and the Watcher session). Only the Telegram runtime activates it,
    # while it holds the Telegram lease with the kill switch off.
    executor.attach_lifecycle(start=feed.start, stop=feed.stop)
    return executor
