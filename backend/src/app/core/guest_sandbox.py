"""Guest demo sandbox invariants shared by the API, services and workers.

A guest sandbox is an organization flagged ``is_guest_sandbox`` and filled with synthetic data.
It must never reach an exchange (BloFin demo or live), Telegram, billing, user management or any
paper/bot worker. This module holds the pieces that need no FastAPI import so workers and
services can use them: the refusal errors, SQL and session helpers, and the path rules the API
gate applies (``app.security.guest``), including the "agent off" rule that keeps guest requests
away from every model call. See ``docs/guest_demo.md``.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Protocol

from sqlalchemy import Boolean, ColumnElement, Uuid, exists, inspect, select
from sqlalchemy import column as sa_column
from sqlalchemy import table as sa_table
from sqlalchemy.orm import Session

from app.core.errors import AppError, ForbiddenError

# Marks seeded Knowledge documents (ingestion_metadata["source"]) so uploads can be counted apart.
GUEST_SEED_SOURCE = "guest-demo-seed"
GUEST_BLOCKED_CODE = "guest_sandbox_blocked"
GUEST_BLOCKED_MESSAGE = "This feature is not available in the demo sandbox."


GUEST_AGENT_DISABLED_CODE = "guest_demo_agent_disabled"
GUEST_AGENT_DISABLED_MESSAGE = (
    "The AI agent is switched off in the demo for security and cost reasons. "
    "Everything else is open to explore."
)


GUEST_DEMO_LIMIT_MESSAGE = (
    "Demo limit reached. This sandbox allows a small number of agent messages and uploads. "
    "Start a new demo later, or sign up for the full app."
)


class GuestDemoLimitError(AppError):
    """A per-sandbox demo limit (rate or size) was reached."""

    status_code = 429
    code = "guest_demo_limit_reached"

    def __init__(self, message: str = GUEST_DEMO_LIMIT_MESSAGE, **details: object) -> None:
        super().__init__(message, details=dict(details))


class GuestSandboxBlockedError(ForbiddenError):
    """A guest sandbox tried something that reaches outside its own synthetic data."""

    code = GUEST_BLOCKED_CODE

    def __init__(self, what: str | None = None) -> None:
        details = {"reason": "guest_sandbox"} if what is None else {"reason": what}
        super().__init__(GUEST_BLOCKED_MESSAGE, details=details)


class GuestDemoAgentDisabledError(ForbiddenError):
    """A guest asked for something that calls a model while the demo agent is switched off."""

    code = GUEST_AGENT_DISABLED_CODE

    def __init__(self) -> None:
        super().__init__(GUEST_AGENT_DISABLED_MESSAGE, details={"reason": "guest_demo_agent_off"})


class _HasGuestFlag(Protocol):
    @property
    def is_guest_sandbox(self) -> bool: ...


def ensure_not_guest(tenant: _HasGuestFlag, *, what: str | None = None) -> None:
    """Refuse a guest tenant. Call at the top of any service that reaches outside the sandbox."""
    if tenant.is_guest_sandbox:
        raise GuestSandboxBlockedError(what)


def organization_is_guest(session: Session, organization_id: uuid.UUID) -> bool:
    """True when the organization is a guest sandbox. An unknown organization is not one.

    Rollback compatibility (PR237 overlay): this module ships into an older package whose
    ``Organization`` model has no ``is_guest_sandbox`` attribute. There the flag is read from
    the table directly, so a guest row still counts as a guest. Only when the database has
    no such column either (a schema older than the guest sandbox, where none can exist) is
    the organization treated as not a guest.
    """
    from app.db.models import Organization

    column = getattr(Organization, "is_guest_sandbox", None)
    if column is not None:
        flag = session.scalar(select(column).where(Organization.id == organization_id))
        return bool(flag)
    columns = inspect(session.connection()).get_columns(Organization.__tablename__)
    if not any(c["name"] == "is_guest_sandbox" for c in columns):
        return False
    table = sa_table(
        Organization.__tablename__,
        sa_column("id", Uuid),
        sa_column("is_guest_sandbox", Boolean),
    )
    flag = session.scalar(select(table.c.is_guest_sandbox).where(table.c.id == organization_id))
    return bool(flag)


def ensure_not_guest_organization(
    session: Session, organization_id: uuid.UUID, *, what: str | None = None
) -> None:
    """Refuse a guest organization id. For workers and services that only hold an id."""
    if organization_is_guest(session, organization_id):
        raise GuestSandboxBlockedError(what)


# Recorded on an indexing job that was not run because its organization is a guest sandbox.
GUEST_INDEXING_OFF_CODE = "guest_demo_agent_off"


def guest_model_calls_off(
    session: Session, organization_id: uuid.UUID | None, settings: Any = None
) -> bool:
    """True when nothing done for this organization may call a model (LLM or embeddings).

    That is: the organization is a guest sandbox and ``guest_demo_agent_enabled`` is off.
    Services and workers use it for work that starts from a guest write but runs outside the
    API gate (queued Knowledge indexing after a journal, lesson or strategy edit).
    """
    if organization_id is None:
        return False
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    if settings.guest_demo_agent_enabled:
        return False
    return organization_is_guest(session, organization_id)


def ensure_guest_model_calls_allowed(
    session: Session, organization_id: uuid.UUID | None, settings: Any = None
) -> None:
    """Refuse, before any model call, work for a guest sandbox while the demo agent is off."""
    if guest_model_calls_off(session, organization_id, settings):
        raise GuestDemoAgentDisabledError()


def not_guest_organization(organization_id_column: Any) -> ColumnElement[bool]:
    """SQL predicate: the row's organization is not a guest sandbox. Use in worker scans."""
    from app.db.models import Organization

    return ~exists(
        select(Organization.id).where(
            Organization.id == organization_id_column,
            Organization.is_guest_sandbox.is_(True),
        )
    )


# --------------------------------------------------------------------------- #
# API path rules (applied by ``app.security.guest`` to guest tokens only)
# --------------------------------------------------------------------------- #

# Route prefixes a guest may use. Everything not listed here is refused for a guest, so a new
# router is closed to guests until it is reviewed and added (tests enforce a decision for each).
GUEST_ALLOWED_PREFIXES: tuple[str, ...] = (
    "/auth/me",
    "/auth/refresh",
    "/auth/logout",
    "/health",
    "/dashboard",
    "/journal",
    "/analytics",
    "/performance",
    "/strategies",
    "/strategy-analytics",
    "/strategy-quality",
    "/strategy-brain",
    "/agent",
    "/chat",
    "/conversations",
    "/knowledge",
    "/risk",
    "/autonomous",
    "/alerts",
    "/notifications",
    "/human-vs-system",
    "/learning-analytics",
    "/validation-priority",
    "/coaching",
    "/lessons",
    "/manual-levels",
    "/positions",
    "/research/day-review",
    "/research/week-review",
    "/research/ideas",
)

# Refused even inside an allowed prefix. (method or "*", compiled path pattern).
_GUEST_BLOCKED_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Read-only live (real-money) journal mirror and BloFin demo account snapshot.
    ("*", re.compile(r"^/journal/live-mirror-status")),
    ("*", re.compile(r"^/journal/live-account")),
    ("*", re.compile(r"^/dashboard/demo-account")),
    # Realtime voice is a paid, long-lived model session.
    ("*", re.compile(r"^/agent/voice")),
    ("*", re.compile(r"^/agent/screenshots")),
    # Telegram and any outbound delivery.
    ("*", re.compile(r"^/alerts/test-telegram")),
    ("*", re.compile(r"^/alerts/deliver")),
    ("*", re.compile(r"^/alerts/delivery")),
    ("*", re.compile(r"^/alerts/routing")),
    ("*", re.compile(r"^/alerts/[^/]+/deliver")),
    ("*", re.compile(r"^/notifications/(telegram|channels)")),
    # Bot settings are shown read-only: a guest cannot arm or change the autonomous bot.
    ("PATCH", re.compile(r"^/autonomous")),
    ("POST", re.compile(r"^/autonomous")),
    ("PUT", re.compile(r"^/autonomous")),
    # The owner's "Close now" list and requests reach the real BloFin demo account.
    ("*", re.compile(r"^/autonomous/demo-trades")),
    # Strategy brain is read-only for guests; templates, observations and lifecycle are writes.
    ("POST", re.compile(r"^/strategy-brain")),
    ("PATCH", re.compile(r"^/strategy-brain")),
    ("PUT", re.compile(r"^/strategy-brain")),
    # The kill switch is a real-trading control: guests may read its status only.
    ("POST", re.compile(r"^/risk/kill-switch")),
    # Research: guests read a synthetic sample day and sample ideas; every write is refused
    # (feedback, ideas and their model drafts).
    ("POST", re.compile(r"^/research")),
    ("PUT", re.compile(r"^/research")),
    ("PATCH", re.compile(r"^/research")),
    ("DELETE", re.compile(r"^/research")),
    # Replay reads candles from an exchange.
    ("*", re.compile(r"^/journal/trades/(.*/)?replay-excursions")),
)


def guest_path_blocked(method: str, path: str) -> bool:
    """True when a guest sandbox must be refused for this request (fail closed)."""
    clean = path.rstrip("/") or "/"
    if not any(clean == p or clean.startswith(p + "/") for p in GUEST_ALLOWED_PREFIXES):
        return True
    verb = method.upper()
    return any(
        (rule_method == "*" or rule_method == verb) and pattern.match(clean)
        for rule_method, pattern in _GUEST_BLOCKED_RULES
    )


# While ``guest_demo_agent_enabled`` is off, every non-GET request under these prefixes is refused
# for a guest unless it is listed in ``_GUEST_AGENT_OFF_WRITES``. Fail closed: a new agent, chat or
# Knowledge write counts as a model call until reviewed. Reads (GET) never call a model and stay
# open, so the agent page, history, memory and Knowledge lists still render.
_GUEST_AGENT_PREFIXES: tuple[str, ...] = ("/agent", "/chat", "/conversations", "/knowledge")

# Writes reviewed to never call a model (LLM or embeddings), directly or through a queued job.
_GUEST_AGENT_OFF_WRITES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("POST", re.compile(r"^/conversations$")),
    ("POST", re.compile(r"^/conversations/[^/]+/proposals$")),
    ("POST", re.compile(r"^/conversations/[^/]+/proposals/[^/]+/(confirm|reject)$")),
    ("DELETE", re.compile(r"^/agent/attachments/[^/]+$")),
    ("POST", re.compile(r"^/agent/memory$")),
    ("PATCH", re.compile(r"^/agent/memory/[^/]+$")),
    ("POST", re.compile(r"^/agent/memory/[^/]+/(confirm|reject)$")),
    ("DELETE", re.compile(r"^/agent/memory/[^/]+$")),
    ("PATCH", re.compile(r"^/agent/saved/[^/]+$")),
    ("POST", re.compile(r"^/knowledge/documents$")),
    ("DELETE", re.compile(r"^/knowledge/documents/[^/]+$")),
)


def guest_agent_path_blocked(method: str, path: str) -> bool:
    """True when a guest request must be refused because the demo agent is switched off."""
    clean = path.rstrip("/") or "/"
    if not any(clean == p or clean.startswith(p + "/") for p in _GUEST_AGENT_PREFIXES):
        return False
    verb = method.upper()
    if verb in {"GET", "HEAD", "OPTIONS"}:
        return False
    return not any(
        rule_method == verb and pattern.match(clean)
        for rule_method, pattern in _GUEST_AGENT_OFF_WRITES
    )
