"""Optional access-token denylist (Redis; in-memory fallback only in local)."""

from __future__ import annotations

import threading
import time
from typing import Protocol

import structlog

from app.core.config import Environment, Settings
from app.core.errors import AppError

logger = structlog.get_logger(__name__)


class TokenDenylistUnavailableError(AppError):
    """Raised when a revocation write cannot be persisted in fail-closed mode."""

    status_code = 503
    code = "token_denylist_unavailable"


class AccessTokenDenylist(Protocol):
    def add(self, jti: str, *, ttl_seconds: int) -> None: ...

    def is_denied(self, jti: str) -> bool: ...

    def revoke_user_tokens(self, user_id: str, *, ttl_seconds: int) -> None:
        """Invalidate every access token issued to ``user_id`` before now (L-5)."""
        ...

    def user_tokens_revoked_before(self, user_id: str) -> int | None:
        """Unix second before which this user's access tokens are void, or ``None``."""
        ...


# A cutoff far in the future voids every token; used when the store cannot be read.
_VOID_ALL = 2**62


class _InMemoryDenylist:
    def __init__(self) -> None:
        self._entries: dict[str, float] = {}
        self._user_cutoffs: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def add(self, jti: str, *, ttl_seconds: int) -> None:
        expires = time.monotonic() + max(ttl_seconds, 1)
        with self._lock:
            self._entries[jti] = expires
            self._purge_locked()

    def is_denied(self, jti: str) -> bool:
        with self._lock:
            self._purge_locked()
            return jti in self._entries

    def revoke_user_tokens(self, user_id: str, *, ttl_seconds: int) -> None:
        with self._lock:
            self._user_cutoffs[user_id] = (int(time.time()), time.monotonic() + max(ttl_seconds, 1))

    def user_tokens_revoked_before(self, user_id: str) -> int | None:
        with self._lock:
            entry = self._user_cutoffs.get(user_id)
            if entry is None:
                return None
            cutoff, expires = entry
            if expires <= time.monotonic():
                del self._user_cutoffs[user_id]
                return None
            return cutoff

    def _purge_locked(self) -> None:
        now = time.monotonic()
        expired = [key for key, exp in self._entries.items() if exp <= now]
        for key in expired:
            del self._entries[key]


class _RedisDenylist:
    def __init__(self, settings: Settings) -> None:
        import redis

        self._settings = settings
        self._client = redis.from_url(
            settings.redis_url,
            socket_connect_timeout=settings.redis_connect_timeout_seconds,
            socket_timeout=settings.redis_connect_timeout_seconds,
            decode_responses=True,
        )
        self._prefix = "auth:deny:"

    def _fail_closed_active(self) -> bool:
        return (
            self._settings.access_token_denylist_fail_closed
            and self._settings.environment is not Environment.LOCAL
        )

    def add(self, jti: str, *, ttl_seconds: int) -> None:
        try:
            self._client.setex(f"{self._prefix}{jti}", max(ttl_seconds, 1), "1")
        except Exception as exc:
            logger.error(
                "access_token_denylist_add_failed",
                error_type=type(exc).__name__,
                fail_closed=self._fail_closed_active(),
            )
            if self._fail_closed_active():
                # Silently succeeding would leave the revoked token usable.
                raise TokenDenylistUnavailableError(
                    "Token revocation is temporarily unavailable. Please retry."
                ) from exc

    def revoke_user_tokens(self, user_id: str, *, ttl_seconds: int) -> None:
        try:
            self._client.setex(
                f"{self._prefix}user:{user_id}", max(ttl_seconds, 1), str(int(time.time()))
            )
        except Exception as exc:
            logger.error(
                "access_token_user_revoke_failed",
                error_type=type(exc).__name__,
                fail_closed=self._fail_closed_active(),
            )
            if self._fail_closed_active():
                raise TokenDenylistUnavailableError(
                    "Token revocation is temporarily unavailable. Please retry."
                ) from exc

    def user_tokens_revoked_before(self, user_id: str) -> int | None:
        try:
            raw = self._client.get(f"{self._prefix}user:{user_id}")
        except Exception as exc:
            logger.error(
                "access_token_user_revoke_check_failed",
                error_type=type(exc).__name__,
                fail_closed=self._settings.access_token_denylist_fail_closed,
            )
            return _VOID_ALL if self._fail_closed_active() else None
        return int(raw) if raw is not None else None

    def is_denied(self, jti: str) -> bool:
        try:
            return bool(self._client.exists(f"{self._prefix}{jti}"))
        except Exception as exc:
            logger.error(
                "access_token_denylist_check_failed",
                error_type=type(exc).__name__,
                fail_closed=self._settings.access_token_denylist_fail_closed,
            )
            return self._fail_closed_active()


class NoOpDenylist:
    def add(self, jti: str, *, ttl_seconds: int) -> None:
        return

    def is_denied(self, jti: str) -> bool:
        return False

    def revoke_user_tokens(self, user_id: str, *, ttl_seconds: int) -> None:
        return

    def user_tokens_revoked_before(self, user_id: str) -> int | None:
        return None


_denylist: AccessTokenDenylist | None = None
_denylist_lock = threading.Lock()


def get_access_token_denylist(settings: Settings) -> AccessTokenDenylist:
    """Return a process-wide denylist backend."""
    global _denylist
    if not settings.access_token_denylist_enabled:
        return NoOpDenylist()
    with _denylist_lock:
        if _denylist is not None:
            return _denylist
        if settings.access_token_denylist_use_redis:
            try:
                _denylist = _RedisDenylist(settings)
                logger.info("access_token_denylist_backend", backend="redis")
                return _denylist
            except Exception as exc:
                # Fail closed outside local: a process-local denylist cannot
                # provide cross-instance revocation, so it is never an
                # acceptable substitute in staging/production (AT-018).
                fallback_allowed = (
                    settings.environment is Environment.LOCAL
                    and settings.rate_limit_allow_in_memory_fallback
                )
                if not fallback_allowed:
                    raise
                logger.warning(
                    "access_token_denylist_redis_unavailable",
                    error_type=type(exc).__name__,
                )
        _denylist = _InMemoryDenylist()
        logger.info("access_token_denylist_backend", backend="memory")
        return _denylist


def reset_access_token_denylist() -> None:
    """Clear cached denylist (tests)."""
    global _denylist
    with _denylist_lock:
        _denylist = None
