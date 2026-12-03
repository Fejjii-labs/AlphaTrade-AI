"""DATABASE_KEEPALIVE_INTERVAL_SECONDS: off by default; a cheap, failure-tolerant ping."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.db import keepalive


def _settings(**overrides: object) -> Settings:
    return Settings(environment="local", **overrides)  # type: ignore[arg-type]


def test_off_by_default() -> None:
    settings = _settings()
    assert settings.database_keepalive_interval_seconds == 0
    assert keepalive.start_database_keepalive(settings, ping=lambda: None) is None


def test_interval_below_a_minute_is_refused() -> None:
    with pytest.raises(ValidationError):
        _settings(database_keepalive_interval_seconds=5)
    assert _settings(database_keepalive_interval_seconds=21600).database_keepalive_interval_seconds


async def test_loop_pings_and_survives_failures(caplog: pytest.LogCaptureFixture) -> None:
    calls: list[int] = []

    def ping() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("postgresql://user:secret@host/db is down")

    task = asyncio.create_task(keepalive.keepalive_loop(0.01, ping))
    for _ in range(200):
        if len(calls) >= 3:
            break
        await asyncio.sleep(0.01)
    await keepalive.stop_database_keepalive(task)
    assert len(calls) >= 3  # the first failure did not stop the loop
    assert task.cancelled() or task.done()
    assert "secret" not in caplog.text


async def test_start_creates_one_task_and_stop_cancels_it() -> None:
    pings: list[int] = []
    settings = _settings(database_keepalive_interval_seconds=60)
    task = keepalive.start_database_keepalive(settings, ping=lambda: pings.append(1))
    assert task is not None and not task.done()
    await keepalive.stop_database_keepalive(task)
    assert task.done()
    assert pings == []  # the first ping waits one interval
    await keepalive.stop_database_keepalive(None)


def test_ping_runs_select_one(monkeypatch: pytest.MonkeyPatch) -> None:
    executed: list[str] = []

    class Connection:
        def __enter__(self) -> Connection:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, statement: object) -> None:
            executed.append(str(statement))

    class Engine:
        def connect(self) -> Connection:
            return Connection()

    monkeypatch.setattr("app.db.session.get_engine", lambda: Engine())
    keepalive.ping_database()
    assert executed == ["SELECT 1"]
