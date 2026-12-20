"""Shared pytest fixtures.

Builds an isolated app instance with explicit, safe settings so tests never
depend on a developer's local ``.env`` or environment.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app
from app.security.rate_limit import reset_rate_limiter
from tests.support.inherited_venue_env import clear_inherited_venue_env

pytest_plugins = (
    "tests.test_workflows",
    "tests.test_market_watcher_scanner_slice_74",
    "tests.test_market_watcher_scanner_slice_75",
    "tests.support.learning_attribution",
    "tests.support.ci_sharding",
)


# pytest-socket allow-list. Loopback covers the CI Postgres service. Unix sockets
# stay open for local sockets. Everything else fails the test with
# SocketConnectBlockedError. This hook is reapplied on every test because
# pytest-socket restores the real socket during teardown, and the full gate
# clears addopts so a CLI flag would not stick.
_LOOPBACK_HOSTS = ["localhost", "127.0.0.1", "::1"]


def _install_suite_network_block() -> None:
    """Refuse outbound TCP/UDP connects for the test that is about to run."""
    from pytest_socket import socket_allow_hosts

    socket_allow_hosts(_LOOPBACK_HOSTS, allow_unix_socket=True)


def _cheap_bcrypt_salts() -> None:
    """Hash test passwords at bcrypt cost 4 instead of the library default 12.

    Cost 12 is about 0.3 s per hash and per login check, paid in thousands of fixtures.
    Only the default cost of new salts changes, and only in the pytest process: the app
    never loads this file, so deployed processes keep cost 12. ``checkpw`` reads the cost
    from the stored hash, so hashes made at either cost still verify.
    """
    import bcrypt

    if getattr(bcrypt.gensalt, "_alphatrade_test_cost", False):
        return
    library_gensalt = bcrypt.gensalt

    def gensalt(rounds: int = 4, prefix: bytes = b"2b") -> bytes:
        return library_gensalt(rounds, prefix)

    gensalt._alphatrade_test_cost = True  # type: ignore[attr-defined]
    bcrypt.gensalt = gensalt


def pytest_configure(config: pytest.Config) -> None:
    """Give each xdist worker a private fixture database before tests import URLs."""
    _cheap_bcrypt_salts()
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:
        return
    from tests.support.postgres_template import assign_worker_database

    assign_worker_database(worker)


@pytest.hookimpl(trylast=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """Block non-loopback connects after pytest-socket's own setup hook."""
    del item
    _install_suite_network_block()


def pytest_sessionstart(session: pytest.Session) -> None:
    """Drop leaked clones, then build fixture templates once for this process."""
    from tests.support.postgres_template import cleanup_owned_databases, prebuild_fixture_templates

    try:
        cleanup_owned_databases()
        prebuild_fixture_templates()
    except Exception:
        return


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None) -> Iterator[None]:
    """Drop function-scoped template clones after fixture teardown."""
    yield
    from tests.support.postgres_template import release_ephemeral_clones

    release_ephemeral_clones()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Drop this process's templates and any clone that outlived its fixture."""
    from tests.support.postgres_template import cleanup_owned_databases

    try:
        cleanup_owned_databases()
    except Exception:
        return


@pytest.fixture(autouse=True)
def _clear_inherited_venue_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep tests off inherited BloFin read-only credentials and staging DSNs."""
    clear_inherited_venue_env(monkeypatch)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _hash_embedding_relevance_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Explicit test config: no relevance floor for SHA-256 mock embeddings.

    Mock embeddings are hash vectors with no semantic signal (normalized cosine
    ~0.5 for any non-identical text), so suites exercising ingest/scope/filter
    plumbing would retrieve nothing under the production floor. Tests of the
    floor itself pass ``rag_min_relevance_score`` to ``Settings`` explicitly.
    """
    monkeypatch.setenv("RAG_MIN_RELEVANCE_SCORE", "0")


@pytest.fixture(autouse=True)
def _isolate_rate_limiter() -> Iterator[None]:
    """Reset shared in-memory rate limit state so tests do not cross-contaminate."""
    reset_rate_limiter()
    yield
    reset_rate_limiter()


@pytest.fixture
def settings() -> Settings:
    """Deterministic, safe settings for tests (paper mode, no real trading)."""
    return Settings(
        environment="local",
        debug=True,
        log_json=False,
        execution_mode="paper",
        enable_real_trading=False,
        rate_limit_use_redis=False,
        market_data_cache_use_redis=False,
        access_token_denylist_use_redis=False,
        provider_mode="mock",
        market_data_provider="mock",
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings=settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def fixture_realtime_model_is_priced(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shared voice fixtures name "gpt-realtime" with synthetic (non-published) rates.

    Register it with token floors so those fixtures still load; the published table
    for real receipts (gpt-realtime-mini etc.) is untouched. Opt-in only: voice test
    modules request it via ``pytestmark = pytest.mark.usefixtures(...)`` so the
    synthetic price never leaks into unrelated tests.
    """
    from decimal import Decimal

    from app.agent_voice import config as voice_config

    floor = Decimal("0.000001")
    monkeypatch.setitem(voice_config.KNOWN_REALTIME_PRICES, "gpt-realtime", (floor,) * 4)
