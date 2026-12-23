"""Mid-cycle heartbeat: a long multi-scope watcher cycle must not look stale.

Staging 22 Dec 2026: a 32-scope cycle took ~95-105 s. The watcher row, the
paper-worker row and the worker flags row are only written around a cycle, so
/health and /health/paper-worker reported STALE / unavailable while the scan
loop was still making progress scope after scope.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session, sessionmaker

import app.services.worker_heartbeat as heartbeat
from app.db.models import Membership, Organization, User
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.db.worker_runtime_state import WORKER_EFFECTIVE_COMPONENT, WorkerRuntimeStateRow
from app.persistence.runtime_health import project_worker_component
from app.persistence.runtime_status import (
    PAPER_WORKER_COMPONENT,
    WATCHER_COMPONENT,
    RuntimeStatusWrite,
    publish_runtime_status,
)
from app.persistence.worker_runtime_state import WorkerRuntimeWrite, publish_worker_runtime_state
from app.schemas.common import MembershipRole
from app.workers.watcher_paper_targets import list_paper_scan_targets
from tests.support.phase6_evaluator import make_world
from tests.test_watcher_paper_runtime import (
    ORG,
    USER,
    _runtime,
    _seed_approved_compiled,
    _settings,
    _sqlite_factory,
)

SCOPES = 32
SECONDS_PER_SCOPE = 3.5  # 32 scopes -> 112 s, above the 90 s stale bound
STALE_AFTER = 90
WORKER_ID = "watcher-paper-a"


@pytest.fixture
def db() -> Iterator[sessionmaker[Session]]:
    factory = _sqlite_factory()
    with factory() as session:
        session.add_all(
            [
                Organization(id=ORG, name="midcycle heartbeat org"),
                User(id=USER, email="midcycle@test.example", hashed_password="not-a-real-hash"),
            ]
        )
        session.flush()
        session.add(Membership(organization_id=ORG, user_id=USER, role=MembershipRole.TRADER))
        session.commit()
        _seed_approved_compiled(session)
    yield factory


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _flags_write(now: datetime) -> WorkerRuntimeWrite:
    return WorkerRuntimeWrite(
        worker_id=WORKER_ID,
        heartbeat_at=now,
        autonomous_internal_paper_env_ceiling=False,
        watcher_orchestration_enabled=True,
        watcher_paper_staging_activation=True,
        telegram_paper_activation_armed=False,
        telegram_interaction_enabled=False,
        telegram_alerts_enabled=False,
        automatic_telegram_delivery_enabled=False,
        risk_model_v2_enabled=None,
        preserve_cycle=True,
    )


def _publish_paper_worker(factory: sessionmaker[Session], *, now: datetime, status: str) -> None:
    """What publish_paper_worker_heartbeat writes: the worker row and the flags row."""

    publish_runtime_status(
        factory,
        RuntimeStatusWrite(
            component=PAPER_WORKER_COMPONENT,
            worker_id=WORKER_ID,
            heartbeat_at=now,
            activation_state=status,
            market_source="paper_worker",
        ),
    )
    publish_worker_runtime_state(factory, _flags_write(now))


Snapshot = dict[str, tuple[str, float | None]]


def _snapshot(factory: sessionmaker[Session], now: datetime) -> Snapshot:
    """Project the three rows exactly as /health and /health/paper-worker do."""

    out: Snapshot = {}
    with factory() as session:
        for name, component in (
            ("watcher", WATCHER_COMPONENT),
            ("paper_worker", PAPER_WORKER_COMPONENT),
        ):
            row = session.get(ControlledRuntimeStatusRow, component)
            if row is not None:
                row.heartbeat_at = _aware(row.heartbeat_at)  # SQLite drops tzinfo
            obs = project_worker_component(row, now=now, stale_after_seconds=STALE_AFTER)
            out[name] = (obs.health_state, obs.heartbeat_age_seconds)
        flags = session.get(WorkerRuntimeStateRow, WORKER_EFFECTIVE_COMPONENT)
        assert flags is not None
        age = (now - _aware(flags.heartbeat_at)).total_seconds()
        out["worker_flags"] = ("STALE" if age > STALE_AFTER else "RUNNING", age)
    return out


def _run_long_cycle(
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    *,
    hang_at: int | None = None,
) -> tuple[SimpleNamespace, list[tuple[int, Snapshot]], list[Snapshot]]:
    with factory() as session:
        base = list_paper_scan_targets(session, symbols=["BTCUSDT"], organization_id=ORG, limit=1)
    assert base
    targets = tuple(replace(base[0], configuration_revision=i) for i in range(SCOPES))
    runtime, clock, _probe, _store = _runtime(
        factory, world=make_world(), target_loader=lambda _s: targets, worker_id=WORKER_ID
    )
    runtime._max_scopes_per_cycle = SCOPES

    observed: list[tuple[int, Snapshot]] = []
    during_hang: list[Snapshot] = []
    original = runtime._scan_one
    count = {"n": 0}

    def slow_scan(session: Session | None, target: object) -> object:
        index = count["n"]
        count["n"] += 1
        if hang_at is not None and index == hang_at:
            # The scan loop is stuck inside one scope: time passes, no scope completes.
            clock.advance(200)
            during_hang.append(_snapshot(factory, clock.now()))
        result = original(session, target)  # type: ignore[arg-type]
        clock.advance(SECONDS_PER_SCOPE)
        observed.append((index, _snapshot(factory, clock.now())))
        return result

    monkeypatch.setattr(runtime, "_scan_one", slow_scan)

    # Rows as the previous cycle's end-of-cycle beats left them.
    for component in (WATCHER_COMPONENT, PAPER_WORKER_COMPONENT):
        publish_runtime_status(
            factory,
            RuntimeStatusWrite(
                component=component,
                worker_id=WORKER_ID,
                heartbeat_at=clock.now(),
                activation_state="running",
                market_source="paper_worker",
            ),
        )
    publish_worker_runtime_state(factory, _flags_write(clock.now()))
    clock.advance(15)  # poll interval before the next cycle starts

    def publish(_settings: object, *, now: datetime, status: str, error: str = "") -> bool:
        _publish_paper_worker(factory, now=now, status=status or "running")
        return True

    monkeypatch.setattr(heartbeat, "publish_paper_worker_heartbeat", publish)

    def cycle() -> SimpleNamespace:
        report = runtime.run_cycle()
        return SimpleNamespace(status=report.reason_code, error="", report=report)

    wrapped = heartbeat.watch_cycle_with_heartbeat(_settings(), cycle, now=clock.now)
    return wrapped(), observed, during_hang


def test_long_multi_scope_cycle_keeps_heartbeats_fresh_while_scopes_progress(
    db: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome, observed, _hang = _run_long_cycle(db, monkeypatch)
    assert len(outcome.report.scans) == SCOPES
    stale = [
        (index, snap)
        for index, snap in observed
        if any(state != "RUNNING" for state, _age in snap.values())
    ]
    assert stale == [], f"heartbeat went stale mid-cycle while scopes progressed: {stale}"


def test_hung_scope_still_fails_closed_as_stale(
    db: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    _outcome, observed, during_hang = _run_long_cycle(db, monkeypatch, hang_at=10)
    assert len(during_hang) == 1
    stuck = during_hang[0]
    assert all(state == "STALE" for state, _age in stuck.values()), stuck
    # Scopes before the hang kept every row fresh.
    before = next(snap for index, snap in observed if index == 9)
    assert all(state == "RUNNING" for state, _age in before.values()), before
