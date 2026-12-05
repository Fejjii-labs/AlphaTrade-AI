"""Publish the Binance REST gate posture and page a ban or a source failover.

The gate (``binance_rest_gate``) already refuses every Binance REST read
while banned. With the Bybit secondary configured the Watcher's sources switch
to Bybit and keep deciding; without it callers fail closed. This module only
makes that state visible: the gate row on ``GET /health/paper-worker``, the
``market_source_failover_active`` / ``market_source_failover_ended`` log lines,
and Telegram: one message when a ban moves market data to Bybit and one when it
is back on Binance (or one ban message when no backup took over). It never
opens the gate, never switches a source and never raises into the watcher cycle.
"""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.schemas.health import MarketDataBanObservation

logger = structlog.get_logger(__name__)

MARKET_GATE_COMPONENT = "market_data_gate"
MARKET_GATE_ALERT_COMPONENT = "market_data_gate_alert"
STARVED_ALERT_SECONDS = 300
FAILOVER_ACTIVE = "market_source_failover_active"
FAILOVER_ENDED = "market_source_failover_ended"
# How long a ban may run before "the backup has not taken over" is paged.
FAILOVER_GRACE_SECONDS = 120
_BYBIT_SECONDARY = "bybit_usdt_perpetual"


class MarketBanPublisher:
    """Called after each watcher cycle. Writes only when the posture changes."""

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]) -> None:
        self._settings = settings
        self._factory = session_factory
        self._published: tuple[object, ...] | None = None
        self._alerted_ban: float | None = None
        self._alerted_starved: float | None = None
        self._failover_symbols: tuple[str, ...] = ()
        self._failover_paged = False
        self._ban_seen: tuple[float | None, datetime] | None = None

    def observe(self, *, now: datetime | None = None) -> None:
        try:
            self._observe(now or datetime.now(UTC))
        except Exception:
            logger.warning("market_ban_visibility_failed")

    def _observe(self, now: datetime) -> None:
        from app.market_contracts.adapters.binance_rest_gate import (
            process_binance_rest_gate_state,
        )

        state = process_binance_rest_gate_state()
        if state is None:
            return
        until = (
            None
            if state.until_epoch is None
            else datetime.fromtimestamp(round(state.until_epoch), tz=UTC)
        )
        key = (state.closed_kind, until, state.last_status_code)
        if key != self._published:
            self._publish(state.closed_kind, until, state.last_status_code, now)
            self._published = key
        self._check_starved(now)
        self._note_failover(banned=state.banned, until=until, now=now)
        if not state.banned or state.ban_started_epoch == self._alerted_ban:
            return
        if self._ban_seen is None or self._ban_seen[0] != state.ban_started_epoch:
            self._ban_seen = (state.ban_started_epoch, now)
        waited = (now - self._ban_seen[1]).total_seconds()
        backup = self._has_backup()
        if backup and not self._failover_paged and waited < FAILOVER_GRACE_SECONDS:
            return  # the first read after the ban switches the source; page that instead
        self._alerted_ban = state.ban_started_epoch
        logger.error("binance_rest_ban_started", until=None if until is None else until.isoformat())
        if not self._failover_paged:
            self._alert(until, now, backup_configured=backup)

    def _has_backup(self) -> bool:
        secondary = getattr(self._settings, "perpetual_evidence_secondary_source", "none")
        return str(secondary).strip().lower() == _BYBIT_SECONDARY

    def _note_failover(self, *, banned: bool, until: datetime | None, now: datetime) -> None:
        """Log every switch to Bybit and back. Page the pair only for a ban.

        A 429 pause or the startup standby also moves reads to Bybit for a
        minute or two; that is logged but would be noise on Telegram.
        """

        from app.market_contracts.adapters.failover import failover_symbols_on_secondary

        symbols = failover_symbols_on_secondary()
        if symbols and not self._failover_symbols:
            logger.warning(
                FAILOVER_ACTIVE, symbols=list(symbols), active=_BYBIT_SECONDARY, banned=banned
            )
        elif self._failover_symbols and not symbols:
            logger.info(FAILOVER_ENDED, symbols=list(self._failover_symbols), active="binance_usdm")
        self._failover_symbols = symbols
        if symbols and banned and not self._failover_paged:
            self._failover_paged = True
            self._page(
                FAILOVER_ACTIVE,
                "Binance USD-M banned this worker's IP (HTTP 418). Market data switched to "
                "Bybit, the backup source, and the Watcher keeps making paper decisions on "
                "Bybit data. Each decision uses one source only. A scan is skipped when "
                "Bybit data is not fresh. It switches back when Binance answers again.",
                {"status": "on_backup", "reason": "http_418", "source": _BYBIT_SECONDARY}
                | ({} if until is None else {"until": until.isoformat()}),
                now,
            )
        elif not symbols and self._failover_paged:
            self._failover_paged = False
            self._page(
                FAILOVER_ENDED,
                "Binance USD-M answers again. Market data switched back from Bybit to Binance.",
                {"status": "on_primary", "source": "binance_usdm"},
                now,
            )

    def _page(self, code: str, message: str, fields: dict[str, str], now: datetime) -> None:
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.worker_heartbeat import RuntimeStatusHeartbeatLedger, raise_prepared_alert

        # One key per switch: the cooldown must never swallow a switch-back.
        fields = fields | {"dedup_key": f"{code}:{now:%Y%m%dT%H%M%S}"}
        alert = ExitMonitorAlert(code=code, severity="warning", message=message, fields=fields)
        ledger = RuntimeStatusHeartbeatLedger(self._factory, component=MARKET_GATE_ALERT_COMPONENT)
        raise_prepared_alert(self._settings, alert, now=now, ledger=ledger)

    def _check_starved(self, now: datetime) -> None:
        """Audit M-5: page once per streak when the request budget has refused every
        Binance read for ``STARVED_ALERT_SECONDS``. Scans fail closed meanwhile."""

        from app.market_contracts.adapters.request_budget import budget_starved_since

        since = budget_starved_since()
        if since is None or since == self._alerted_starved:
            return
        if now.timestamp() - since < STARVED_ALERT_SECONDS:
            return
        self._alerted_starved = since
        minutes = int((now.timestamp() - since) // 60)
        logger.error("binance_request_budget_starved", minutes=minutes)
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.worker_heartbeat import RuntimeStatusHeartbeatLedger, raise_prepared_alert

        alert = ExitMonitorAlert(
            code="market_data_starved",
            severity="critical",
            message=(
                f"For {minutes} minutes every Binance market read has been refused by the "
                "bot's own request limit. Scans are skipped (no trades on old prices). "
                "Open positions keep their BloFin stops."
            ),
            fields={
                "status": "starved",
                "source": "binance_usdm",
                "dedup_key": "market_data_starved",
            },
        )
        ledger = RuntimeStatusHeartbeatLedger(self._factory, component=MARKET_GATE_ALERT_COMPONENT)
        raise_prepared_alert(self._settings, alert, now=now, ledger=ledger)

    def _publish(
        self, kind: str | None, until: datetime | None, status: int | None, now: datetime
    ) -> None:
        from app.persistence.runtime_status import RuntimeStatusWrite, publish_runtime_status

        state = {"ban": "banned", "rate_limit": "rate_limited"}.get(kind or "", "open")
        publish_runtime_status(
            self._factory,
            RuntimeStatusWrite(
                component=MARKET_GATE_COMPONENT,
                worker_id=self._settings.watcher_paper_worker_id[:80],
                heartbeat_at=now,
                activation_state=state,
                lease_expires_at=until,
                last_error_code="" if status is None else f"http_{status}",
                market_source="binance_usdm",
            ),
        )

    def _alert(
        self, until: datetime | None, now: datetime, *, backup_configured: bool = False
    ) -> None:
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.worker_heartbeat import RuntimeStatusHeartbeatLedger, raise_prepared_alert

        if backup_configured:
            message = (
                "Binance USD-M banned this worker's IP (HTTP 418) and the Bybit backup has "
                "not taken over yet. The Watcher makes no paper decisions until Bybit data "
                "is fresh or the ban ends."
            )
        else:
            message = (
                "Binance USD-M banned this worker's IP (HTTP 418). No backup source is "
                "configured, so market reads are paused and the Watcher makes no paper "
                "decisions until the ban ends."
            )
        alert = ExitMonitorAlert(
            code="market_data_banned",
            severity="critical",
            message=message,
            fields={
                "status": "banned",
                "reason": "http_418",
                "source": "binance_usdm",
                "until": "" if until is None else until.isoformat(),
                "dedup_key": "market_data_banned",
            },
        )
        ledger = RuntimeStatusHeartbeatLedger(self._factory, component=MARKET_GATE_ALERT_COMPONENT)
        raise_prepared_alert(self._settings, alert, now=now, ledger=ledger)


def project_market_ban(row: object | None, *, now: datetime) -> MarketDataBanObservation:
    """``banned`` only while the published deadline is still in the future."""

    if row is None:
        return MarketDataBanObservation()
    state = str(getattr(row, "activation_state", "")) or "unknown"
    until = getattr(row, "lease_expires_at", None)
    code = str(getattr(row, "last_error_code", ""))
    status = int(code[5:]) if code.startswith("http_") and code[5:].isdigit() else None
    live = until is not None and until > now
    return MarketDataBanObservation(
        banned=state == "banned" and live,
        state=state if live or state == "open" else "open",
        until=until,
        last_status_code=status,
        observed_at=getattr(row, "heartbeat_at", None),
    )
