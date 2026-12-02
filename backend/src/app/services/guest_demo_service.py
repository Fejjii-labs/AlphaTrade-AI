"""Guest demo sandbox lifecycle: create, expire and delete (docs/guest_demo.md).

A sandbox is one organization (``is_guest_sandbox``), one owner user with no password, a
membership, a tight per-sandbox quota, and synthetic data from ``guest_demo_seed``. Nothing
here touches an exchange, Telegram or billing.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import ColumnElement, Table, delete, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.db.base import Base
from app.db.models import Membership, Organization, OrganizationQuota, User
from app.schemas.auth import AuthResponse, GuestDemoStatus
from app.schemas.common import MembershipRole
from app.services.auth_service import AuthService

logger = structlog.get_logger(__name__)

GUEST_EMAIL_DOMAIN = "guest-demo.example"
GUEST_ORG_PREFIX = "Guest demo "
# Not a bcrypt hash: verify_password() rejects it, so a guest user can never sign in by password.
_NO_PASSWORD = "!guest-sandbox-no-password"
SANDBOX_FULL_MESSAGE = "The demo is full right now. Please try again in a little while."


@dataclass(frozen=True, slots=True)
class CleanupReport:
    organizations_deleted: int
    rows_deleted: int
    vector_documents_purged: int


def guest_demo_status(settings: Settings) -> GuestDemoStatus:
    return GuestDemoStatus(
        enabled=settings.guest_demo_enabled,
        ttl_hours=settings.guest_demo_ttl_hours,
        daily_message_limit=settings.guest_demo_daily_message_limit,
    )


def expired_sandbox_ids(
    session: Session, *, now: datetime | None = None, limit: int | None = None
) -> list[uuid.UUID]:
    """Guest sandboxes whose 24 h window has passed, oldest first."""
    stmt = (
        select(Organization.id)
        .where(
            Organization.is_guest_sandbox.is_(True),
            Organization.guest_expires_at <= (now or datetime.now(UTC)),
        )
        .order_by(Organization.guest_expires_at)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


def live_sandbox_count(session: Session, *, now: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(Organization)
            .where(Organization.is_guest_sandbox.is_(True), Organization.guest_expires_at > now)
        )
        or 0
    )


class GuestDemoService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        auth_service: AuthService,
        *,
        clock: type[datetime] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._auth = auth_service
        self._now = (clock or datetime).now

    def create_sandbox(self) -> AuthResponse:
        """Create one isolated sandbox and sign its owner in. Caller commits."""
        if not self._settings.guest_demo_enabled:
            raise NotFoundError("Not found.")
        now = self._now(UTC)
        self._lock_creation()
        self._sweep_expired_best_effort()
        if (
            live_sandbox_count(self._session, now=now)
            >= self._settings.guest_demo_max_live_sandboxes
        ):
            raise ServiceUnavailableError(
                SANDBOX_FULL_MESSAGE, details={"reason": "guest_demo_full"}
            )
        token = secrets.token_hex(6)
        org = Organization(
            id=uuid.uuid4(),
            name=f"{GUEST_ORG_PREFIX}{token}",
            is_guest_sandbox=True,
            guest_expires_at=now + timedelta(hours=self._settings.guest_demo_ttl_hours),
        )
        user = User(
            id=uuid.uuid4(),
            email=f"guest-{token}@{GUEST_EMAIL_DOMAIN}",
            hashed_password=_NO_PASSWORD,
            email_verified=True,
            timezone="UTC",
        )
        self._session.add_all([org, user])
        self._session.flush()
        self._session.add(
            Membership(user_id=user.id, organization_id=org.id, role=MembershipRole.OWNER)
        )
        self._session.add(self._quota(org.id))
        self._session.flush()

        from app.services.guest_demo_seed import seed_guest_sandbox

        seed_guest_sandbox(
            self._session, self._settings, organization_id=org.id, user_id=user.id, now=now
        )
        tokens = self._auth.issue_guest_tokens(user=user, organization_id=org.id)
        logger.info("guest_sandbox_created", organization_id=str(org.id))
        return self._auth._build_auth_response(user, org, tokens, MembershipRole.OWNER)

    def _sweep_expired_best_effort(self) -> None:
        """Free a few expired sandboxes first so the cap reflects live ones (never blocks)."""
        from app.workers.guest_demo_cleanup import default_vector_store, sweep_expired

        try:
            with self._session.begin_nested():
                sweep_expired(
                    self._session,
                    self._settings,
                    store=default_vector_store(self._settings),
                    limit=5,
                )
        except Exception as exc:
            logger.warning("guest_sandbox_sweep_failed", error=type(exc).__name__)

    def _lock_creation(self) -> None:
        """Serialize the capacity check so concurrent clicks cannot overshoot the cap."""
        if self._session.get_bind().dialect.name == "postgresql":
            self._session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": 7_203_001})

    def _quota(self, organization_id: uuid.UUID) -> OrganizationQuota:
        """Tight per-sandbox AI budget, enforced by the existing quota service."""
        s = self._settings
        return OrganizationQuota(
            organization_id=organization_id,
            daily_request_limit=s.guest_demo_daily_message_limit * 20,
            limit_agent_chat=s.guest_demo_daily_message_limit,
            limit_agent_narrative=s.guest_demo_daily_message_limit,
            limit_rag_ingest=max(s.guest_demo_upload_max_count, 1) * 2,
            limit_market_analyze=0,
            limit_paper_execution=20,
            monthly_token_limit=s.guest_demo_daily_token_cap,
            monthly_cost_limit=Decimal("1.00"),
            plan_id="guest_demo",
        )

    def delete_expired(self, *, vector_purger: VectorPurger | None = None) -> CleanupReport:
        """Delete expired sandboxes and every row they own. Caller commits."""
        ids = expired_sandbox_ids(self._session, now=self._now(UTC))
        return delete_sandboxes(self._session, ids, vector_purger=vector_purger)


def delete_sandboxes(
    session: Session,
    organization_ids: list[uuid.UUID],
    *,
    vector_purger: VectorPurger | None = None,
) -> CleanupReport:
    """Delete guest sandbox organizations and all rows scoped to them.

    Refuses any id that is not a guest sandbox, so a bug here can never delete a real tenant.
    """
    safe_ids = list(
        session.scalars(
            select(Organization.id).where(
                Organization.id.in_(organization_ids), Organization.is_guest_sandbox.is_(True)
            )
        )
    )
    if not safe_ids:
        return CleanupReport(0, 0, 0)
    purged = vector_purger(session, safe_ids) if vector_purger is not None else 0
    _allow_history_deletes(session)
    rows = _delete_org_rows(session, safe_ids)
    session.flush()
    logger.info("guest_sandboxes_deleted", count=len(safe_ids), rows=rows)
    return CleanupReport(len(safe_ids), rows, purged)


from collections.abc import Callable  # noqa: E402

VectorPurger = Callable[[Session, list[uuid.UUID]], int]


def _allow_history_deletes(session: Session) -> None:
    """Let this transaction delete rows the PostgreSQL immutability triggers protect.

    Strategy versions and lifecycle events (and journal history) refuse DELETE, and a sandbox
    always owns some. ``session_replication_role = replica`` skips triggers for this
    transaction only; it needs a role that may set it. Without that right the error is raised
    and the sandbox stays for the next pass (see docs/guest_demo.md, open risk).
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(text("SET LOCAL session_replication_role = replica"))


def _rows(result: Any) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


def _scope_clause(
    table: Table,
    organization_ids: list[uuid.UUID],
    user_ids: list[uuid.UUID],
    _seen: frozenset[str] = frozenset(),
) -> ColumnElement[bool] | None:
    """SQL predicate for the rows of ``table`` that belong to the sandboxes, or None.

    A table is scoped directly by ``organization_id``, or through a foreign key to a scoped
    parent table (e.g. strategy versions reach the organization via their strategy), or by a
    sandbox ``user_id`` when it has no organization link at all.
    """
    if "organization_id" in table.c:
        return table.c.organization_id.in_(organization_ids)
    clauses: list[ColumnElement[bool]] = []
    for fk in table.foreign_key_constraints:
        parent = fk.referred_table
        if (
            parent.name in _seen
            or parent.name in {"organizations", "users"}
            or len(fk.columns) != 1
        ):
            continue
        parent_scope = _scope_clause(parent, organization_ids, user_ids, _seen | {table.name})
        if parent_scope is None:
            continue
        column = fk.columns[0]
        parent_pk = fk.elements[0].column
        clauses.append(column.in_(select(parent_pk).where(parent_scope)))
    if "user_id" in table.c and user_ids:
        clauses.append(table.c.user_id.in_(user_ids))
    return or_(*clauses) if clauses else None


def _delete_org_rows(session: Session, organization_ids: list[uuid.UUID]) -> int:
    """Delete every row owned by the sandboxes, children first (reverse dependency order)."""
    user_ids = list(
        session.scalars(
            select(Membership.user_id).where(Membership.organization_id.in_(organization_ids))
        )
    )
    total = 0
    for table in reversed(Base.metadata.sorted_tables):
        if table.name in {"organizations", "users"}:
            continue
        clause = _scope_clause(table, organization_ids, user_ids)
        if clause is not None:
            total += _rows(session.execute(delete(table).where(clause)))
    if user_ids:
        total += _rows(session.execute(delete(User).where(User.id.in_(user_ids))))
    total += _rows(
        session.execute(delete(Organization).where(Organization.id.in_(organization_ids)))
    )
    return total
