"""Optional database keep-alive for the API (``DATABASE_KEEPALIVE_INTERVAL_SECONDS``).

A free Supabase project pauses after about a week without activity. When the
interval is above 0, one background task runs ``SELECT 1`` on that interval
through the normal pool. Failures are logged (exception type only) and never
raised; the task stops when the API shuts down.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

import structlog
from sqlalchemy import text

from app.core.config import Settings

logger = structlog.get_logger(__name__)


def ping_database() -> None:
    from app.db.session import get_engine

    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))


async def keepalive_loop(interval_seconds: float, ping: Callable[[], None]) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.to_thread(ping)
            logger.debug("database_keepalive_ok")
        except Exception as exc:
            # Never log exception text: DB errors can carry connection details.
            logger.warning("database_keepalive_failed", error=type(exc).__name__)


def start_database_keepalive(
    settings: Settings, ping: Callable[[], None] = ping_database
) -> asyncio.Task[None] | None:
    interval = settings.database_keepalive_interval_seconds
    if interval <= 0:
        return None
    logger.info("database_keepalive_enabled", interval_seconds=interval)
    return asyncio.create_task(keepalive_loop(interval, ping), name="database_keepalive")


async def stop_database_keepalive(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
