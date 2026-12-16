"""Research "Day review": compute and store one review per UTC day in the worker (read-only).

For the configured bot organization (never a guest sandbox) the paper worker calls
``run_day_review_cycle`` on its 10-minute trade-review cadence. Each call recomputes at most
``MAX_DAYS_PER_CYCLE`` due days: today when its row is older than an hour, and each of the
last ``LOOKBACK_DAYS`` days once after it closes, then hourly while a simulated trade is
still open, until ``final``. Today's recompute is incremental: a setup whose stored result is
settled and whose inputs are unchanged is reused, so only new and open setups read candles.

Candles are Binance USD-M public klines through the allowlisted read-only client and the
process-wide rate gate the watcher uses. Nothing here places, changes or cancels an order,
changes a setting, calls BloFin or sends a message. See ``docs/plans/research_day_review.md``.
"""

from __future__ import annotations

import threading
import time as _time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.guest_sandbox import organization_is_guest
from app.db.research_day_review import ResearchDayReviewRow
from app.services.day_review_setups import (
    GATES,
    MAX_SETUP_ROWS,
    DaySetup,
    day_bounds,
    load_day_setups,
    setup_rows_truncated,
)
from app.services.day_review_sim import (
    HTF_HISTORY_BARS,
    SIM_VERSION,
    Candle,
    LadderSettings,
    SimResult,
    not_simulated,
    simulate,
)

logger = structlog.get_logger(__name__)

CANDLE_SOURCE = "binance_usdm_public"
PATH_INTERVAL = "5m"
HORIZON = timedelta(days=3)  # candles read after the day ends; a trade open after that stays open
REFRESH = timedelta(hours=1)
LOOKBACK_DAYS = 7
MAX_DAYS_PER_CYCLE = 2
_INTERVAL_MINUTES = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "2h": 120, "4h": 240}
# Chart reads also serve the daily candle; the simulation itself reads 5 minutes to 4 hours.
_READ_MINUTES = {**_INTERVAL_MINUTES, "1d": 1440}
_SETTLED_NOT_SIMULATED = frozenset(
    {
        "no_target",
        "price_through_stop_at_entry",
        "price_past_first_target_at_entry",
        "no_plan",
        "dline_fractions_unreadable",
        "invalidated_by_price",
        "invalidation_unavailable",
    }
)


class CandleReader(Protocol):
    def __call__(self, symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        """Closed candles with ``start <= interval_start`` and ``interval_end <= end``."""
        ...


def ladder_settings(settings: Settings) -> LadderSettings:
    """The live ladder switches the governed demo planner reads (``governed_blofin_demo``)."""

    return LadderSettings(
        ladder_families=frozenset(
            str(f).strip().lower() for f in settings.governed_demo_ladder_families
        ),
        tp1_r=Decimal(str(settings.governed_demo_ladder_tp1_r)),
        nested_targets=str(settings.governed_demo_nested_ladder_targets),
        breakeven=bool(settings.governed_demo_ladder_breakeven),
    )


# --------------------------------------------------------------------------- candles


def binance_candle_reader(settings: Settings) -> CandleReader:
    """Paginated ``/fapi/v1/klines`` reads, closed candles only.

    A page asks only for the candles still missing (Binance charges 1, 2, 5 or 10
    weight by ``limit``), and the reads count against the process's shared Binance
    budget instead of a private one. A full budget fails the read at once: the
    review is not urgent and the next cycle retries.
    """

    from app.market_contracts.adapters.evidence_pool import shared_binance_evidence_pool
    from app.market_contracts.adapters.http import ReadOnlyHttpGetClient

    def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        minutes = _READ_MINUTES[interval]
        step = timedelta(minutes=minutes)
        client = ReadOnlyHttpGetClient(
            base_url=settings.market_data_futures_base_url,
            timeout_seconds=10.0,
            failure_label="Day review Binance USD-M",
            fail_fast_rate_limits=True,
            budget=shared_binance_evidence_pool(settings).budget,
        )
        out: list[Candle] = []
        cursor = start
        try:
            for _ in range(20):  # bounded: 20 x 1500 candles
                if cursor >= end:
                    break
                page = min(1500, max(int((end - cursor) / step) + 2, 1))
                rows = client.get_json(
                    "/fapi/v1/klines",
                    {
                        "symbol": symbol,
                        "interval": interval,
                        "startTime": int(cursor.timestamp() * 1000),
                        "endTime": int(end.timestamp() * 1000) - 1,
                        "limit": page,
                    },
                )
                batch = [_kline(row, step) for row in rows or []]
                batch = [c for c in batch if c.interval_start >= cursor and c.interval_end <= end]
                if not batch:
                    break
                out.extend(batch)
                cursor = batch[-1].interval_end
                if len(rows) < page:
                    break
        finally:
            client.close()
        return out

    return read


def _kline(row: Sequence[Any], step: timedelta) -> Candle:
    start = datetime.fromtimestamp(int(row[0]) / 1000, tz=UTC)
    return Candle(
        start,
        start + step,
        Decimal(str(row[1])),
        Decimal(str(row[2])),
        Decimal(str(row[3])),
        Decimal(str(row[4])),
    )


@dataclass
class _CacheEntry:
    at: float
    candles: list[Candle]


_CACHE: dict[tuple[str, str, datetime, datetime], _CacheEntry] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SECONDS = 60.0
_CACHE_MAX = 128


def cached(reader: CandleReader) -> CandleReader:
    """A short in-process cache for the API's chart reads (one owner, a few charts)."""

    def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        key = (symbol, interval, start, end)
        now = _time.monotonic()
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit is not None and now - hit.at < _CACHE_TTL_SECONDS:
                return hit.candles
        candles = reader(symbol, interval, start, end)
        with _CACHE_LOCK:
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k].at))
            _CACHE[key] = _CacheEntry(now, candles)
        return candles

    return read


# --------------------------------------------------------------------------- compute


def compute_review(
    session: Session,
    *,
    organization_id: UUID,
    day: date,
    now: datetime,
    read_candles: CandleReader,
    ladder: LadderSettings,
    previous: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The review payload of one day (``setups``, ``summary``, ``what_if``, ``final``)."""

    setups = load_day_setups(session, organization_id=organization_id, day=day)
    _start, day_end = day_bounds(day)
    horizon_end = min(now, day_end + HORIZON)
    reused: dict[str, dict[str, Any]] = {}
    to_simulate: list[DaySetup] = []
    for setup in setups:
        prior = (previous or {}).get(setup.key)
        if prior is not None and _reusable(prior, setup):
            reused[setup.key] = dict(prior["sim"]) if prior.get("sim") else {}
        elif setup.plan is not None:
            to_simulate.append(setup)
    results = _simulate_all(to_simulate, read_candles, ladder, horizon_end)
    views = [setup_view(s, reused.get(s.key), results.get(s.key)) for s in setups]
    # A result that can still change keeps the day open: an open trade, or a setup not
    # simulated for a reason the next run may clear (candles unavailable, none yet).
    pending = any(_unsettled(v["sim"]) or (v["real"] or {}).get("status") == "open" for v in views)
    final = now >= day_end + HORIZON or (now >= day_end and not pending)
    summary = summarize(views)
    if setup_rows_truncated(session, organization_id=organization_id, day=day):
        # The page says "showing the first N setups" instead of truncating silently.
        summary["truncated"] = True
        summary["setup_row_limit"] = MAX_SETUP_ROWS
    return {
        "setups": views,
        "summary": summary,
        "what_if": what_if(views),
        "final": final,
    }


def _unsettled(sim: Mapping[str, Any] | None) -> bool:
    if not sim:
        return False
    if sim.get("status") == "open":
        return True
    return sim.get("status") == "not_simulated" and sim.get("reason") not in _SETTLED_NOT_SIMULATED


def _reusable(prior: Mapping[str, Any], setup: DaySetup) -> bool:
    if prior.get("fingerprint") != setup.fingerprint():
        return False
    sim = prior.get("sim")
    if sim is None:
        return setup.plan is None
    if sim.get("status") == "closed":
        return True
    return sim.get("status") == "not_simulated" and sim.get("reason") in _SETTLED_NOT_SIMULATED


def _simulate_all(
    setups: Sequence[DaySetup],
    read_candles: CandleReader,
    ladder: LadderSettings,
    horizon_end: datetime,
) -> dict[str, SimResult]:
    by_symbol: dict[str, list[DaySetup]] = {}
    for setup in setups:
        by_symbol.setdefault(setup.symbol, []).append(setup)
    results: dict[str, SimResult] = {}
    for symbol, group in sorted(by_symbol.items()):
        plans = [s.plan for s in group if s.plan is not None]
        first = min(p.confirmed_at for p in plans)
        try:
            path = read_candles(symbol, PATH_INTERVAL, first, horizon_end)
            trigger: dict[str, list[Candle]] = {}
            for setup in group:
                tf = setup.timeframe
                if tf in trigger or tf not in _INTERVAL_MINUTES or setup.plan is None:
                    continue
                step = timedelta(minutes=_INTERVAL_MINUTES[tf])
                earliest = min(s.plan.confirmed_at for s in group if s.plan and s.timeframe == tf)
                trigger[tf] = read_candles(
                    symbol, tf, earliest - step * (HTF_HISTORY_BARS + 1), horizon_end
                )
        except Exception:
            logger.warning("day_review_candles_unavailable", symbol=symbol, exc_info=True)
            for setup in group:
                results[setup.key] = not_simulated("candles_unavailable")
            continue
        for setup in group:
            assert setup.plan is not None
            try:
                results[setup.key] = simulate(
                    setup.plan,
                    settings=ladder,
                    path=path,
                    trigger_bars=trigger.get(setup.timeframe, []),
                )
            except Exception:
                # One unreadable plan must not cost the whole day its review.
                logger.warning("day_review_simulation_failed", setup_key=setup.key, exc_info=True)
                results[setup.key] = not_simulated("simulation_error")
    return results


def setup_view(
    setup: DaySetup, reused: dict[str, Any] | None, result: SimResult | None
) -> dict[str, Any]:
    if reused is not None:
        sim: dict[str, Any] | None = reused or None
    elif result is not None:
        sim = result.as_dict()
    elif setup.outcome != "never_confirmed":
        sim = not_simulated("no_plan").as_dict()
    else:
        sim = None
    plan = setup.plan
    return {
        "key": setup.key,
        "symbol": setup.symbol,
        "timeframe": setup.timeframe,
        "direction": setup.direction.value,
        "family": setup.family,
        "stage": setup.stage,
        "observed_at": setup.observed_at.isoformat(),
        "state": setup.state,
        "outcome": setup.outcome,
        "reached_final_check": setup.reached_final_check,
        "skip_reason": setup.skip_reason,
        "gate": setup.gate,
        "duplicates": len(setup.setup_ids),
        "plan": None
        if plan is None
        else {
            "confirmed_at": plan.confirmed_at.isoformat(),
            "entry": None if setup.plan_entry is None else str(setup.plan_entry),
            "stop": str(plan.stop),
            "targets": [str(t) for t in plan.targets],
        },
        "markers": [
            {
                "kind": m.kind,
                "time": m.time.isoformat(),
                "price": None if m.price is None else str(m.price),
            }
            for m in setup.markers
        ],
        "real": None
        if setup.real_status is None
        else {"status": setup.real_status, "r": setup.real_r},
        "sim": sim,
        "fingerprint": setup.fingerprint(),
    }


def summarize(views: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts for the summary line. "All eligible" = every setup that reached the final
    check, simulated with the live ladder (fees ignored)."""

    eligible = [v for v in views if v["reached_final_check"]]
    simulated = [v for v in eligible if (v.get("sim") or {}).get("r") is not None]
    return {
        "setups": len(views),
        "reached_final_check": len(eligible),
        "traded": sum(1 for v in views if v["outcome"] == "traded"),
        "turned_down": sum(1 for v in views if v["outcome"] == "turned_down"),
        "never_confirmed": sum(1 for v in views if v["outcome"] == "never_confirmed"),
        "all_eligible_simulated": len(simulated),
        "all_eligible_r": round(sum(float(v["sim"]["r"]) for v in simulated), 2),
        "all_eligible_open": sum(1 for v in simulated if v["sim"]["status"] == "open"),
        "coins": sorted({str(v["symbol"]) for v in views}),
    }


def what_if(views: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Per gate: the day's turned-down setups it refused and how they would have done."""

    rows = []
    for gate, label in GATES:
        refused = [v for v in views if v["outcome"] == "turned_down" and v.get("gate") == gate]
        simulated = [v for v in refused if (v.get("sim") or {}).get("r") is not None]
        rs = [float(v["sim"]["r"]) for v in simulated]
        rows.append(
            {
                "gate": gate,
                "label": label,
                "refused": len(refused),
                "simulated": len(simulated),
                "wins": sum(1 for r in rs if r > 0),
                "losses": sum(1 for r in rs if r < 0),
                "open": sum(1 for v in simulated if v["sim"]["status"] == "open"),
                "total_r": round(sum(rs), 2),
                "setup_keys": [v["key"] for v in refused],
            }
        )
    return rows


# --------------------------------------------------------------------------- store


def store_review(
    session: Session,
    *,
    organization_id: UUID,
    day: date,
    now: datetime,
    read_candles: CandleReader,
    ladder: LadderSettings,
) -> ResearchDayReviewRow:
    """Compute and upsert the row of ``day`` (one row per organization and day)."""

    row = session.scalar(
        select(ResearchDayReviewRow).where(
            ResearchDayReviewRow.organization_id == organization_id,
            ResearchDayReviewRow.day == day,
        )
    )
    previous = None
    if row is not None and row.sim_version == SIM_VERSION and row.ladder == ladder.as_dict():
        previous = {str(s["key"]): s for s in row.setups or []}
    payload = compute_review(
        session,
        organization_id=organization_id,
        day=day,
        now=now,
        read_candles=read_candles,
        ladder=ladder,
        previous=previous,
    )
    if row is None:
        row = ResearchDayReviewRow(organization_id=organization_id, day=day)
        session.add(row)
    row.computed_at = now
    row.final = bool(payload["final"])
    row.sim_version = SIM_VERSION
    row.candle_source = CANDLE_SOURCE
    row.setup_count = len(payload["setups"])
    row.ladder = ladder.as_dict()
    row.summary = payload["summary"]
    row.setups = payload["setups"]
    row.what_if = payload["what_if"]
    session.flush()
    return row


def due_days(session: Session, *, organization_id: UUID, now: datetime) -> list[date]:
    """Today first, then closed days newest first; at most ``MAX_DAYS_PER_CYCLE``."""

    today = now.date()
    days = [today - timedelta(days=i) for i in range(LOOKBACK_DAYS + 1)]
    rows = {
        r.day: r
        for r in session.scalars(
            select(ResearchDayReviewRow).where(
                ResearchDayReviewRow.organization_id == organization_id,
                ResearchDayReviewRow.day.in_(days),
            )
        )
    }
    due: list[date] = []
    for day in days:
        row = rows.get(day)
        _start, day_end = day_bounds(day)
        computed = None if row is None else _aware(row.computed_at)
        if row is None:
            due.append(day)
        elif row.final:
            continue
        elif computed is not None and day < today and computed < day_end:
            due.append(day)  # first computation after the day closed
        elif computed is None or now - computed >= REFRESH:
            due.append(day)
    return due[:MAX_DAYS_PER_CYCLE]


def run_day_review_cycle(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    now: datetime,
    read_candles: CandleReader | None = None,
) -> int:
    """Worker entry: compute the due days of the bot organization. Never raises."""

    try:
        organization_id = UUID(settings.governed_blofin_demo_organization_id)
    except (ValueError, TypeError):
        return 0
    now = _aware(now)
    reader = read_candles or binance_candle_reader(settings)
    ladder = ladder_settings(settings)
    written = 0
    try:
        with session_factory() as session:
            if organization_is_guest(session, organization_id):
                return 0
            days = due_days(session, organization_id=organization_id, now=now)
        for day in days:
            with session_factory() as session:
                try:
                    store_review(
                        session,
                        organization_id=organization_id,
                        day=day,
                        now=now,
                        read_candles=reader,
                        ladder=ladder,
                    )
                    session.commit()
                    written += 1
                except IntegrityError:
                    session.rollback()  # another worker wrote the same day first
    except Exception:
        logger.warning("day_review_cycle_failed", exc_info=True)
    if written:
        logger.info("day_reviews_written", count=written)
    return written


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
