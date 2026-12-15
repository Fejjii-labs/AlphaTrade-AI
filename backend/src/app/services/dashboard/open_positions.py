"""Open positions for the dashboard. Read-only, from the database only.

Nothing here calls BloFin or any market provider. Sources:

- Bot trades: open Journal trades of the configured governed BloFin demo account, with
  the stop and target legs of their stored plan (``partial_exits``) and the recorded
  partial exits and stop moves (``position_exit_events``), as the Journal shows them.
- Hand-placed BloFin demo trades: the open Journal rows the manual mirror keeps.
- Current price: the worker's saved market monitor price, else the mark price of the
  saved BloFin demo snapshot. Each carries its source and time; a price that is not
  fresh is reported as stale and no price-based figure is computed from it.
- Guest sandbox: the sandbox's own seeded open trades with a made-up sample price.
  No real account row, snapshot or market price is read for a guest.

Dollar figures are price move times coins, before fees and funding.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFoundError, ValidationAppError
from app.db.models import (
    ExecutionCommand,
    JournalTrade,
    TradePlanRevision,
    UserStrategy,
    UserStrategyVersion,
)
from app.db.position_exit_events import PositionExitEventRow
from app.market_monitor.persisted import PersistedMarketMonitorReader
from app.schemas.common import JournalTradeSource, JournalTradeStatus, TradeDirection
from app.schemas.dashboard_open_positions import (
    DashboardOpenPositions,
    OpenPosition,
    OpenPositionPrice,
    OpenPositionTarget,
)
from app.security.tenant import TenantContext
from app.services.blofin_demo_manual_mirror import DEMO_ACCOUNT
from app.services.blofin_sync_service import BloFinSyncService
from app.services.dashboard.demo_account import project_demo_account
from app.services.display_names import family_label
from app.services.journal_trade_service import coins_per_contract
from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled
from app.services.partial_exits.paper_terms import (
    PartialExitTerms,
    is_ladder_payload,
    parse_partial_exit_terms,
)

_LIMIT = 50
_GOVERNED_DEMO_POLICY = "governed-blofin-demo/v1"
_MANUAL_SOURCES = (
    JournalTradeSource.BLOFIN_DEMO_MANUAL,
    JournalTradeSource.MANUAL_DEMO_TEST,
    JournalTradeSource.MANUAL,
)
# The demo snapshot is saved every 30-60 s; an older mark price is not a current price.
_MARK_MAX_AGE = timedelta(seconds=120)
_CLOCK_SKEW = timedelta(seconds=5)
_CENT = Decimal("0.01")
# A target counts as filled within lot rounding of its planned size.
_FILLED_SHARE = Decimal("0.99")
# Guest sample price: share of the way from entry to the next open target (after a
# partial exit), or to the stop / first target (before one).
_SAMPLE_PROGRESS = Decimal("0.6")
_SAMPLE_DRAWDOWN = Decimal("0.25")
_STORED = Decimal("1E-12")
_FAMILIES = {"d-line": "D-line", "nested": "Nested", "sfp": "SFP"}


@dataclass(frozen=True, slots=True)
class _Row:
    trade: JournalTrade
    kind: str
    plan: TradePlanRevision | None = None
    can_close: bool = False


@dataclass(frozen=True, slots=True)
class _Leg:
    order: int
    label: str
    price: Decimal | None
    quantity: Decimal | None  # coins
    fraction: Decimal | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def open_positions(
    session: Session, settings: Settings, tenant: TenantContext, *, demo_marks: bool
) -> DashboardOpenPositions:
    """Open positions of the tenant's organization. ``demo_marks``: the saved BloFin demo
    snapshot belongs to this organization and may supply a mark price."""

    now = _now()
    organization_id = tenant.organization_id
    prices: _Prices | None = None
    if tenant.is_guest_sandbox:
        rows = _sample_rows(session, organization_id)
    else:
        rows = _bot_rows(session, settings, organization_id)
        rows += _manual_rows(session, organization_id, {row.trade.id for row in rows})
        prices = _Prices(session, settings, organization_id, now, demo_marks=demo_marks)
    families = _strategy_families(session, organization_id, rows)
    events = _exit_events(session, organization_id, rows)
    items = [
        _position(row, events.get(row.trade.execution_lifecycle_id, []), families, prices)
        for row in rows
    ]
    return DashboardOpenPositions(sample=tenant.is_guest_sandbox, generated_at=now, items=items)


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #


def _open_trades(organization_id: UUID):  # type: ignore[no-untyped-def]
    return (
        JournalTrade.organization_id == organization_id,
        JournalTrade.status == JournalTradeStatus.OPEN,
        JournalTrade.entry_price.is_not(None),
    )


def _bot_rows(session: Session, settings: Settings, organization_id: UUID) -> list[_Row]:
    try:
        scope = (
            UUID(settings.governed_blofin_demo_organization_id),
            UUID(settings.governed_blofin_demo_user_id),
            UUID(settings.governed_blofin_demo_account_id),
        )
    except (TypeError, ValueError):
        return []
    if scope[0] != organization_id:
        return []
    closable = partial_exits_enabled(settings, BLOFIN_DEMO_VENUE)
    found = session.execute(
        select(JournalTrade, TradePlanRevision)
        .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
        .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
        .where(
            *_open_trades(organization_id),
            ExecutionCommand.organization_id == organization_id,
            ExecutionCommand.user_id == scope[1],
            ExecutionCommand.account_id == scope[2],
            TradePlanRevision.execution_venue == BLOFIN_DEMO_VENUE,
            TradePlanRevision.execution_policy_version == _GOVERNED_DEMO_POLICY,
        )
        .order_by(JournalTrade.entry_time, JournalTrade.id)
        .limit(_LIMIT)
    ).all()
    rows: list[_Row] = []
    for trade, plan in found:
        risk = _risk(plan.semantic_payload)
        # Same rule as the Bot page list: "Close now" exists for ladder trades only.
        ladder = risk is not None and is_ladder_payload(risk)
        rows.append(_Row(trade, "bot", plan, can_close=closable and ladder))
    return rows


def _manual_rows(session: Session, organization_id: UUID, skip: set[UUID]) -> list[_Row]:
    trades = session.scalars(
        select(JournalTrade)
        .where(
            *_open_trades(organization_id),
            JournalTrade.source.in_(_MANUAL_SOURCES),
            JournalTrade.exchange == DEMO_ACCOUNT.exchange,
            JournalTrade.external_ref.like(f"{DEMO_ACCOUNT.open_prefix}%"),
        )
        .order_by(JournalTrade.entry_time, JournalTrade.id)
        .limit(_LIMIT)
    )
    return [_Row(trade, "manual") for trade in trades if trade.id not in skip]


def _sample_rows(session: Session, organization_id: UUID) -> list[_Row]:
    trades = session.scalars(
        select(JournalTrade)
        .where(*_open_trades(organization_id))
        .order_by(JournalTrade.entry_time, JournalTrade.id)
        .limit(_LIMIT)
    )
    return [_Row(trade, "manual" if trade.source in _MANUAL_SOURCES else "bot") for trade in trades]


def _version_id(row: _Row) -> UUID | None:
    plan_version = row.plan.strategy_version_id if row.plan is not None else None
    return row.trade.strategy_version_id or plan_version


def _strategy_families(
    session: Session, organization_id: UUID, rows: list[_Row]
) -> dict[UUID, str]:
    ids = {version for row in rows if (version := _version_id(row)) is not None}
    if not ids:
        return {}
    found = session.execute(
        select(UserStrategyVersion.id, UserStrategy.setup_type)
        .join(UserStrategy, UserStrategy.id == UserStrategyVersion.strategy_id)
        .where(UserStrategy.organization_id == organization_id, UserStrategyVersion.id.in_(ids))
    )
    return {version: family_label(setup_type) for version, setup_type in found}


def _strategy(row: _Row, families: dict[UUID, str]) -> str:
    if row.kind == "manual":
        return "Manual"
    version = _version_id(row)
    if version is not None and families.get(version):
        return families[version]
    words = (row.trade.strategy_label or "").replace("·", " ").split()
    return _FAMILIES.get(words[0].lower(), "Bot") if words else "Bot"


def _exit_events(
    session: Session, organization_id: UUID, rows: list[_Row]
) -> dict[UUID | None, list[PositionExitEventRow]]:
    ids = {row.trade.execution_lifecycle_id for row in rows} - {None}
    grouped: dict[UUID | None, list[PositionExitEventRow]] = defaultdict(list)
    if not ids:
        return grouped
    found = session.scalars(
        select(PositionExitEventRow)
        .where(
            PositionExitEventRow.organization_id == organization_id,
            PositionExitEventRow.execution_lifecycle_id.in_(ids),
        )
        .order_by(PositionExitEventRow.occurred_at, PositionExitEventRow.event_key)
    )
    for event in found:
        grouped[event.execution_lifecycle_id].append(event)
    return grouped


# --------------------------------------------------------------------------- #
# Prices
# --------------------------------------------------------------------------- #


class _Prices:
    """Current price per symbol from saved rows only: market monitor, then demo mark."""

    def __init__(
        self,
        session: Session,
        settings: Settings,
        organization_id: UUID,
        now: datetime,
        *,
        demo_marks: bool,
    ) -> None:
        self._session = session
        self._settings = settings
        self._organization_id = organization_id
        self._now = now
        self._demo_marks = demo_marks
        self._reader = PersistedMarketMonitorReader(session, settings=settings, clock=lambda: now)
        self._marks: dict[tuple[str, str], OpenPositionPrice] | None = None

    def get(self, symbol: str, side: str) -> OpenPositionPrice:
        feed = self._feed(symbol)
        if feed is not None and not feed.stale:
            return feed
        if self._marks is None:
            self._marks = self._load_marks() if self._demo_marks else {}
        mark = self._marks.get((symbol, side))
        if mark is not None and not mark.stale:
            return mark
        return feed or mark or OpenPositionPrice()

    def _feed(self, symbol: str) -> OpenPositionPrice | None:
        try:
            quote = self._reader.view(symbol).snapshot.current_price
        except ValidationAppError:
            return None  # the monitor does not follow this coin
        if quote is None:
            return None
        usable = (
            quote.usable_as_current_market_price
            and quote.is_live
            and not quote.is_mock
            and not quote.fallback_used
        )
        return OpenPositionPrice(
            value=quote.price, source="market_feed", as_of=quote.source_time, stale=not usable
        )

    def _load_marks(self) -> dict[tuple[str, str], OpenPositionPrice]:
        try:
            snapshot = BloFinSyncService(self._session, self._settings).latest(
                organization_id=self._organization_id
            )
        except NotFoundError:
            return {}
        account = project_demo_account(snapshot, settings=self._settings, can_refresh=False)
        if account.synced_at is None or account.status not in {"ok", "degraded", "stale"}:
            return {}
        age = self._now - account.synced_at
        fresh = account.status != "stale" and -_CLOCK_SKEW <= age <= _MARK_MAX_AGE
        return {
            (_symbol(position.symbol), position.side): OpenPositionPrice(
                value=position.mark_price,
                source="blofin_demo_mark",
                as_of=account.synced_at,
                stale=not fresh,
            )
            for position in account.positions
            if position.mark_price is not None and position.mark_price > 0
        }


# --------------------------------------------------------------------------- #
# One position
# --------------------------------------------------------------------------- #


def _symbol(value: str) -> str:
    return value.upper().replace("-", "")


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() else None


def _stored(value: object) -> Decimal | None:
    """A stored exit figure without float noise (SQLite keeps numerics as floats)."""
    amount = _decimal(value)
    if amount is None:
        return None
    # Trailing zeros dropped, but always plain digits: never "1E+2" for 100.
    return Decimal(format(amount.quantize(_STORED).normalize(), "f"))


def _money(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(_CENT, rounding=ROUND_HALF_EVEN)


def _risk(payload: object) -> dict[str, object] | None:
    risk = payload.get("risk_and_exits") if isinstance(payload, dict) else None
    return risk if isinstance(risk, dict) else None


def _planned_legs(targets: object, size: Decimal | None) -> list[_Leg]:
    legs: list[_Leg] = []
    for index, raw in enumerate(targets if isinstance(targets, list) else [], start=1):
        if not isinstance(raw, dict):
            continue
        price = _decimal(raw.get("price"))
        if price is None or price <= 0:
            continue
        fraction = _decimal(raw.get("size_fraction"))
        label = str(raw.get("label") or "").strip()[:20]
        if label.lower() in {"", "tp"}:
            label = f"TP{index}"
        both = size is not None and fraction is not None
        legs.append(_Leg(index, label, price, size * fraction if both else None, fraction))  # type: ignore[operator]
    return legs


def _plan_levels(row: _Row, size: Decimal | None) -> tuple[Decimal | None, list[_Leg]]:
    """First stop and target legs: the bot's own ladder when the plan is one, else the
    plan's stop and targets, else what the Journal row carries."""

    trade = row.trade
    payload = row.plan.semantic_payload if row.plan is not None else None
    if isinstance(payload, dict) and size is not None and trade.entry_price is not None:
        per_contract = coins_per_contract(row.plan)
        terms = parse_partial_exit_terms(
            payload,
            direction=trade.direction,
            entry_price=trade.entry_price,
            position_size=size / per_contract,
        )
        if isinstance(terms, PartialExitTerms):
            legs = [
                _Leg(leg.order, f"TP{leg.order}", leg.price, leg.quantity * per_contract)
                for leg in terms.ladder.target_legs
            ]
            runner = terms.ladder.runner_leg
            if runner is not None:
                legs.append(_Leg(runner.order, "Runner", None, runner.quantity * per_contract))
            return terms.initial_stop, legs
    stop = _decimal(trade.planned_stop_price)
    targets: object = trade.planned_targets
    risk = _risk(payload)
    if risk is not None:
        try:
            plan_stop = _decimal(risk["stop"]["value"])  # type: ignore[index]
            plan_targets: object = [
                {
                    "price": target["price"]["value"],
                    "size_fraction": target["quantity_fraction"],
                    "label": f"TP{target['order']}",
                }
                for target in risk["targets"]  # type: ignore[attr-defined]
            ]
        except (KeyError, TypeError):
            plan_stop, plan_targets = None, None
        stop = stop or plan_stop
        targets = targets or plan_targets
    return stop, _planned_legs(targets, size)


def _sample_price(
    row: _Row, entry: Decimal, stop: Decimal | None, legs: list[_Leg], filled: dict[int, Decimal]
) -> Decimal:
    """Made-up price for a guest sandbox, so the three sample positions differ: after a
    partial exit, most of the way to the next target; an untouched bot trade a little
    against it; a hand-placed one a little in profit."""

    ahead = next(
        (
            leg.price
            for leg in legs
            if leg.price is not None
            and not (
                leg.quantity is not None
                and filled.get(leg.order, Decimal("0")) >= leg.quantity * _FILLED_SHARE
            )
        ),
        None,
    )
    if filled and ahead is not None:
        return entry + (ahead - entry) * _SAMPLE_PROGRESS
    if row.kind == "bot" and stop is not None:
        return entry + (stop - entry) * _SAMPLE_DRAWDOWN
    return entry if ahead is None else entry + (ahead - entry) * _SAMPLE_DRAWDOWN


def _owner_resizes(events: list[PositionExitEventRow], per_contract: Decimal) -> dict[int, Decimal]:
    """Take-profit legs an owner partial close resized (stored with its fill), in coins."""

    changed: dict[int, Decimal] = defaultdict(Decimal)
    for event in events:
        evidence = event.evidence if isinstance(event.evidence, dict) else {}
        for key, value in evidence.items():
            if event.event_kind == "fill" and str(key).startswith("leg_delta_"):
                delta = _decimal(value)
                if delta is not None:
                    changed[int(str(key).removeprefix("leg_delta_"))] += delta * per_contract
    return dict(changed)


def _position(
    row: _Row,
    events: list[PositionExitEventRow],
    families: dict[UUID, str],
    prices: _Prices | None,
) -> OpenPosition:
    trade = row.trade
    entry = trade.entry_price
    assert entry is not None  # filtered in the query
    long = trade.direction is TradeDirection.LONG
    sign = Decimal("1") if long else Decimal("-1")
    size = _decimal(trade.size)
    size = size if size is not None and size > 0 else None
    # Bot exits are recorded in contracts; the Journal size is in coins.
    per_contract = coins_per_contract(row.plan)
    fills = [
        (event.leg_order if event.fill_kind == "target" else None, quantity * per_contract, price)
        for event in events
        if event.event_kind == "fill"
        and (quantity := _stored(event.quantity)) is not None
        and (price := _stored(event.price)) is not None
    ]
    moves = [
        new_stop
        for event in events
        if event.event_kind == "stop_move"
        and event.tightened is not False
        and (new_stop := _stored(event.new_stop)) is not None
    ]
    filled: dict[int, Decimal] = defaultdict(Decimal)
    taken: dict[int, Decimal] = defaultdict(Decimal)
    for order, quantity, price in fills:
        if order is not None:
            filled[order] += quantity
            taken[order] += (price - entry) * sign * quantity
    closed = sum((quantity for _, quantity, _ in fills), Decimal("0"))
    remaining = max(size - closed, Decimal("0")) if size is not None else None
    realized = sum(((price - entry) * sign * quantity for _, quantity, price in fills), Decimal(0))

    first_stop, legs = _plan_levels(row, size)
    resized = _owner_resizes(events, per_contract)
    legs = [
        replace(leg, quantity=leg.quantity + resized[leg.order])
        if leg.quantity is not None and leg.order in resized
        else leg
        for leg in legs
    ]
    stop = moves[-1] if moves else first_stop
    if prices is None:
        price_now = OpenPositionPrice(
            value=_sample_price(row, entry, stop, legs, filled), source="sample", stale=False
        )
    else:
        price_now = prices.get(_symbol(trade.symbol), "long" if long else "short")

    position = OpenPosition(
        trade_id=trade.id,
        symbol=trade.symbol,
        direction="long" if long else "short",
        strategy=_strategy(row, families),
        kind=row.kind,
        opened_at=trade.entry_time,
        entry_price=entry,
        quantity=remaining,
        price=price_now,
        realized_pnl=_money(realized) if fills else None,
        stop_price=stop,
        stop_moved=stop is not None and first_stop is not None and stop != first_stop,
        targets=[_target(leg, entry, sign, size, filled, taken) for leg in legs],
        can_close=row.can_close,
    )
    current = price_now.value
    if price_now.stale or current is None or current <= 0:
        return position
    move = (current - entry) * sign
    position.unrealized_pnl_percent = _money(move / entry * 100)
    pnl = move * remaining if remaining is not None else None
    position.unrealized_pnl = _money(pnl)
    risk_per_coin = abs(entry - first_stop) if first_stop is not None else None
    if risk_per_coin:
        # R against the $ risked at entry, so R and $ always agree.
        share = remaining / size if remaining is not None and size is not None else Decimal("1")
        position.unrealized_r = _money(move * share / risk_per_coin)
    if stop is not None:
        gap = (current - stop) * sign
        position.stop_distance_percent = _money(gap / current * 100)
        position.risk_from_here = _money(gap * remaining) if remaining is not None else None
    return position


def _target(
    leg: _Leg,
    entry: Decimal,
    sign: Decimal,
    size: Decimal | None,
    filled: dict[int, Decimal],
    taken: dict[int, Decimal],
) -> OpenPositionTarget:
    done = filled.get(leg.order, Decimal("0"))
    left = max(leg.quantity - done, Decimal("0")) if leg.quantity is not None else None
    if done <= 0:
        status = "open"
    elif leg.quantity is None or done >= leg.quantity * _FILLED_SHARE:
        status, left = "filled", None
    else:
        status = "partial"
    share = leg.fraction
    if leg.quantity is not None and size:
        share = leg.quantity / size
    if_hit = (leg.price - entry) * sign * left if leg.price is not None and left else None
    return OpenPositionTarget(
        label=leg.label,
        price=leg.price,
        size_percent=None if share is None else (share * 100).quantize(Decimal("0.1")),
        status=status,
        pnl_if_hit=_money(if_hit),
        realized_pnl=_money(taken[leg.order]) if done > 0 else None,
    )
