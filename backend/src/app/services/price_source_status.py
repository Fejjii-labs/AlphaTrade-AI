"""Which price source the bot reads: published by the worker, shown on the Bot page.

The Watcher reads Binance USD-M perpetuals and moves a coin to Bybit USDT
perpetuals when Binance limits or bans the server (``adapters.failover``),
then back when Binance is healthy. After each watcher cycle
``PriceSourcePublisher`` writes the current source to one runtime-status row
(``market_price_source``) and, on each switch, one record into a ring of
``SWITCH_SLOTS`` rows (``market_source_switch_<n>``). The current row is
rewritten at least every ``REFRESH_SECONDS`` so a reader can tell a live
report from a stale one; ``project_price_source`` turns a stale or missing
report into ``unknown``. While the Binance gate is closed and no coin has moved
yet the state is ``switching`` (backup configured) or ``paused`` (none): never
a green "Binance". Nothing here switches a source, reaches an exchange or
raises into the watcher cycle. Columns are reused as below (no migration):

current row:  activation_state = state, last_scan_at = since,
              last_error_code = reason, last_scan_reason = backup coins (csv),
              request_count = number of backup coins,
              market_source = "binance_refused" while the gate is closed, else the venue.
switch rows:  heartbeat_at = when, market_source = from, activation_state = to,
              last_error_code = reason, last_scan_reason = coins (csv),
              request_count = number of coins, lease_epoch = sequence (newest = highest).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast, get_args

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.schemas.price_source import (
    PriceSourceReason,
    PriceSourceState,
    PriceSourceSwitch,
    PriceSourceView,
)

logger = structlog.get_logger(__name__)

PRICE_SOURCE_COMPONENT = "market_price_source"
SWITCH_COMPONENT_PREFIX = "market_source_switch_"
SWITCH_SLOTS = 5
REFRESH_SECONDS = 60
STALE_FLOOR_SECONDS = 300
BINANCE_REFUSED = "binance_refused"
_BYBIT_SECONDARY = "bybit_usdt_perpetual"
_VENUE = {"binance": "binance_usdm", "bybit": _BYBIT_SECONDARY, "mixed": "mixed"}
_STATES: frozenset[str] = frozenset(get_args(PriceSourceState))
_REASONS: frozenset[str] = frozenset(get_args(PriceSourceReason))
_SWITCH_REASONS = ("banned", "rate_limited", "unreachable")
_CSV_LIMIT = 64


@dataclass(frozen=True, slots=True)
class PriceSourceSnapshot:
    state: str
    reason: str = ""
    backup_coins: tuple[str, ...] = ()
    # Binance refuses reads right now (the gate is closed).
    refused: bool = False

    @property
    def recorded(self) -> bool:
        """States the switch history records. ``switching`` and a short pause are not."""

        return self.state in ("binance", "bybit", "mixed") or (
            self.state == "paused" and self.reason == "banned"
        )


def coin_of(symbol: str) -> str:
    """``BTCUSDT`` -> ``BTC``."""

    upper = symbol.strip().upper()
    for quote in ("USDT", "USDC"):
        if upper.endswith(quote) and len(upper) > len(quote):
            return upper[: -len(quote)]
    return upper


def _gate_reason(gate_kind: str | None, last_status_code: int | None) -> str:
    if gate_kind == "ban":
        return "banned"
    if gate_kind == "rate_limit":
        # The startup standby also reads as a rate-limit pause, with no 429 behind it.
        return "rate_limited" if last_status_code in (418, 429) else "on_hold"
    return ""


def summarize_price_source(
    states: Iterable[Any],
    *,
    gate_kind: str | None,
    backup_configured: bool,
    last_status_code: int | None = None,
) -> PriceSourceSnapshot:
    """One snapshot from the tracked symbols (``FailoverVenueState``) and the Binance gate."""

    items = list(states)
    backup = [item for item in items if item.on_secondary]
    closed = gate_kind is not None
    gate_reason = _gate_reason(gate_kind, last_status_code)
    if not backup:
        if not closed:
            return PriceSourceSnapshot(state="binance")
        state = "switching" if backup_configured else "paused"
        return PriceSourceSnapshot(state=state, reason=gate_reason, refused=True)
    reasons = {str(item.reason) for item in backup}
    if gate_kind == "ban":
        reason = "banned"
    else:
        reason = next((code for code in _SWITCH_REASONS if code in reasons), "") or gate_reason
    if len(backup) == len(items):
        return PriceSourceSnapshot(state="bybit", reason=reason)
    coins = tuple(sorted({coin_of(str(item.symbol)) for item in backup}))
    return PriceSourceSnapshot(state="mixed", reason=reason, backup_coins=coins, refused=closed)


class PriceSourcePublisher:
    """Called after each watcher cycle. Never raises."""

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]) -> None:
        self._settings = settings
        self._factory = session_factory
        self._current: PriceSourceSnapshot | None = None
        self._since: datetime | None = None
        # The last state the history recorded, and since when (survives "switching").
        self._recorded: str | None = None
        self._recorded_since: datetime | None = None
        self._seq: int | None = None
        self._written_at: datetime | None = None
        # A restart found the backup persisted and starts on an open Binance.
        self._restart_back = False

    def observe(self, *, now: datetime | None = None) -> None:
        try:
            self._observe(now or datetime.now(UTC))
        except Exception as exc:
            logger.warning("price_source_status_failed", error_type=type(exc).__name__)

    def _observe(self, now: datetime) -> None:
        from app.market_contracts.adapters.binance_rest_gate import (
            process_binance_rest_gate_state,
        )
        from app.market_contracts.adapters.failover import failover_venue_states

        gate = process_binance_rest_gate_state()
        if gate is None:
            return  # no Binance reads in this process: nothing to report
        states = failover_venue_states()
        snapshot = summarize_price_source(
            states,
            gate_kind=gate.closed_kind,
            backup_configured=self._has_backup(),
            last_status_code=getattr(gate, "last_status_code", None),
        )
        if self._seq is None:
            self._resume(snapshot)
        fresh = (
            self._written_at is not None
            and (now - self._written_at).total_seconds() < REFRESH_SECONDS
        )
        if snapshot == self._current and fresh:
            return
        since = self._since or now
        switch: PriceSourceSwitch | None = None
        if self._current is None or snapshot.state != self._current.state:
            since = now
            if snapshot.recorded and snapshot.state == self._recorded:
                since = self._recorded_since or now  # back after a short unrecorded spell
            elif snapshot.state in ("bybit", "mixed") and self._recorded in (None, "binance"):
                since = _earliest_switch(states, now)
            if snapshot.recorded and self._recorded not in (None, snapshot.state):
                switch = PriceSourceSwitch(
                    at=since,
                    from_source=cast(PriceSourceState, self._recorded),
                    to_source=cast(PriceSourceState, snapshot.state),
                    reason=_switch_reason(snapshot, restart=self._restart_back),
                    coins=list(snapshot.backup_coins),
                    coin_count=len(snapshot.backup_coins),
                )
        self._write(snapshot, since, now, switch=switch)

    def _has_backup(self) -> bool:
        secondary = getattr(self._settings, "perpetual_evidence_secondary_source", "none")
        return str(secondary).strip().lower() == _BYBIT_SECONDARY

    def _resume(self, snapshot: PriceSourceSnapshot) -> None:
        """Seed from the persisted rows once, so a restart keeps "since" and the ring."""

        with self._factory() as session:
            rows = load_price_source_rows(session)
        ring = sorted(_switch_rows(rows), key=_seq)
        self._seq = _seq(ring[-1]) if ring else 0
        row = rows.get(PRICE_SOURCE_COMPONENT)
        state = str(getattr(row, "activation_state", ""))
        if row is not None and state in _STATES:
            since = getattr(row, "last_scan_at", None)
            self._current = PriceSourceSnapshot(
                state=state,
                reason=str(getattr(row, "last_error_code", "")),
                backup_coins=_coins(getattr(row, "last_scan_reason", "")),
                refused=str(getattr(row, "market_source", "")) == BINANCE_REFUSED,
            )
            self._since = _aware(since) if isinstance(since, datetime) else None
            if self._current.recorded:
                self._recorded, self._recorded_since = state, self._since
        if self._recorded is None and ring:
            latest = ring[-1]
            target = str(getattr(latest, "activation_state", ""))
            at = getattr(latest, "heartbeat_at", None)
            if target in _STATES:
                self._recorded = target
                self._recorded_since = _aware(at) if isinstance(at, datetime) else None
        # Its sources start on Binance: an open Binance after a backup is a real switch back.
        self._restart_back = snapshot.state == "binance" and self._recorded not in (
            None,
            "binance",
        )

    def _write(
        self,
        snapshot: PriceSourceSnapshot,
        since: datetime,
        now: datetime,
        *,
        switch: PriceSourceSwitch | None,
    ) -> None:
        from app.persistence.runtime_status import RuntimeStatusWrite, publish_runtime_statuses

        worker = str(getattr(self._settings, "watcher_paper_worker_id", ""))[:80]
        venue = BINANCE_REFUSED if snapshot.refused else _VENUE.get(snapshot.state, "")
        writes = [
            RuntimeStatusWrite(
                component=PRICE_SOURCE_COMPONENT,
                worker_id=worker,
                heartbeat_at=now,
                activation_state=snapshot.state,
                last_scan_at=since,
                last_error_code=snapshot.reason,
                last_scan_reason=_csv(snapshot.backup_coins),
                request_count=len(snapshot.backup_coins),
                market_source=venue,
            )
        ]
        seq = self._seq or 0
        if switch is not None:
            seq += 1
            writes.append(
                RuntimeStatusWrite(
                    component=f"{SWITCH_COMPONENT_PREFIX}{seq % SWITCH_SLOTS}",
                    worker_id=worker,
                    heartbeat_at=switch.at,
                    activation_state=switch.to_source,
                    market_source=switch.from_source,
                    last_error_code=switch.reason or "",
                    last_scan_reason=_csv(tuple(switch.coins)),
                    request_count=switch.coin_count,
                    lease_epoch=seq,
                )
            )
            logger.info(
                "market_price_source_switched",
                from_source=switch.from_source,
                to_source=switch.to_source,
                reason=switch.reason,
            )
        publish_runtime_statuses(self._factory, writes)
        self._seq = seq
        self._current = snapshot
        self._since = since
        self._written_at = now
        if snapshot.recorded:
            self._recorded, self._recorded_since = snapshot.state, since
            self._restart_back = False


def _switch_reason(snapshot: PriceSourceSnapshot, *, restart: bool) -> PriceSourceReason | None:
    if snapshot.state == "binance":
        return "restart" if restart else "recovered"
    return cast(PriceSourceReason, snapshot.reason) if snapshot.reason in _REASONS else None


def _earliest_switch(states: Sequence[Any], now: datetime) -> datetime:
    times = [
        _aware(item.since)
        for item in states
        if item.on_secondary and isinstance(item.since, datetime) and _aware(item.since) <= now
    ]
    return min(times, default=now)


def _csv(coins: tuple[str, ...]) -> str:
    """The coins that fit the 64-character column. The row's count says how many in all."""

    kept: list[str] = []
    for coin in coins:
        if len(",".join([*kept, coin])) > _CSV_LIMIT:
            break
        kept.append(coin)
    return ",".join(kept)


def _coins(value: object) -> tuple[str, ...]:
    return tuple(part for part in str(value or "").split(",") if part)


def _count(row: object, coins: Sequence[str]) -> int:
    value = getattr(row, "request_count", 0)
    return max(len(coins), value if isinstance(value, int) else 0)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _seq(row: object) -> int:
    value = getattr(row, "lease_epoch", 0)
    return value if isinstance(value, int) else 0


def _switch_rows(rows: Mapping[str, object]) -> list[object]:
    return [row for name, row in rows.items() if name.startswith(SWITCH_COMPONENT_PREFIX)]


# --------------------------------------------------------------------------- read side


def load_price_source_rows(session: Session) -> dict[str, ControlledRuntimeStatusRow]:
    """The current row and the switch ring, keyed by component."""

    statement = select(ControlledRuntimeStatusRow).where(
        or_(
            ControlledRuntimeStatusRow.component == PRICE_SOURCE_COMPONENT,
            ControlledRuntimeStatusRow.component.startswith(SWITCH_COMPONENT_PREFIX),
        )
    )
    return {row.component: row for row in session.scalars(statement).all()}


def price_source_stale_after_seconds(settings: object) -> int:
    """A report older than this is "unknown": the worker's freshness window, at least 5 min."""

    from app.services.worker_heartbeat import paper_worker_stale_after_seconds

    return max(STALE_FLOOR_SECONDS, paper_worker_stale_after_seconds(settings))


def project_price_source(
    rows: Mapping[str, object], *, now: datetime, stale_after_seconds: int
) -> PriceSourceView:
    """The Bot page view. A missing, stale or unreadable report is ``unknown``."""

    switches = _project_switches(rows)
    row = rows.get(PRICE_SOURCE_COMPONENT)
    checked = getattr(row, "heartbeat_at", None)
    checked_at = _aware(checked) if isinstance(checked, datetime) else None
    state = str(getattr(row, "activation_state", ""))
    fresh = (
        checked_at is not None
        and (now - checked_at).total_seconds() <= stale_after_seconds
        and checked_at <= now + timedelta(seconds=60)
    )
    if row is None or not fresh or state not in _STATES:
        return PriceSourceView(state="unknown", checked_at=checked_at, switches=switches)
    since = getattr(row, "last_scan_at", None)
    reason = str(getattr(row, "last_error_code", ""))
    mixed = state == "mixed"
    coins = list(_coins(getattr(row, "last_scan_reason", ""))) if mixed else []
    return PriceSourceView(
        state=cast(PriceSourceState, state),
        since=_aware(since) if isinstance(since, datetime) else None,
        reason=cast(PriceSourceReason, reason)
        if state != "binance" and reason in _REASONS
        else None,
        backup_coins=coins,
        backup_coin_count=_count(row, coins) if mixed else 0,
        others_paused=mixed and str(getattr(row, "market_source", "")) == BINANCE_REFUSED,
        checked_at=checked_at,
        switches=switches,
    )


def _project_switches(rows: Mapping[str, object]) -> list[PriceSourceSwitch]:
    items: list[tuple[int, PriceSourceSwitch]] = []
    for row in _switch_rows(rows):
        at = getattr(row, "heartbeat_at", None)
        source = str(getattr(row, "market_source", ""))
        target = str(getattr(row, "activation_state", ""))
        if not isinstance(at, datetime) or source not in _STATES or target not in _STATES:
            continue
        reason = str(getattr(row, "last_error_code", ""))
        coins = list(_coins(getattr(row, "last_scan_reason", "")))
        items.append(
            (
                _seq(row),
                PriceSourceSwitch(
                    at=_aware(at),
                    from_source=cast(PriceSourceState, source),
                    to_source=cast(PriceSourceState, target),
                    reason=cast(PriceSourceReason, reason) if reason in _REASONS else None,
                    coins=coins,
                    coin_count=_count(row, coins),
                ),
            )
        )
    items.sort(key=lambda pair: pair[0], reverse=True)
    return [switch for _, switch in items[:SWITCH_SLOTS]]


def sample_price_source(now: datetime) -> PriceSourceView:
    """Guest demo: on Binance now, after a sample night on the Bybit backup."""

    back = (now - timedelta(hours=3)).replace(second=0, microsecond=0)
    away = back - timedelta(hours=2, minutes=4)
    return PriceSourceView(
        state="binance",
        since=back,
        checked_at=now.replace(microsecond=0),
        simulation=True,
        switches=[
            PriceSourceSwitch(
                at=back, from_source="bybit", to_source="binance", reason="recovered"
            ),
            PriceSourceSwitch(at=away, from_source="binance", to_source="bybit", reason="banned"),
        ],
    )


def price_source_view(
    session: Session, settings: Settings, *, organization_id: Any, now: datetime | None = None
) -> PriceSourceView:
    """Owner: the worker's report (platform-wide market data). Guest sandbox: a sample."""

    from app.core.guest_sandbox import organization_is_guest

    moment = now or datetime.now(UTC)
    if organization_is_guest(session, organization_id):
        return sample_price_source(moment)
    return project_price_source(
        load_price_source_rows(session),
        now=moment,
        stale_after_seconds=price_source_stale_after_seconds(settings),
    )
