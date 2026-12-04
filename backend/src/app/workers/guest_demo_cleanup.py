"""Deletes expired guest demo sandboxes, their rows, their Qdrant vectors and their files.

Runs as a supervised auxiliary of the worker when ``GUEST_DEMO_ENABLED`` is on, and as
``python -m app.workers.guest_demo_cleanup`` for a cron. Sandbox creation also sweeps a small
batch, so expiry never depends on this job alone. It only ever deletes organizations flagged
``is_guest_sandbox`` (see ``delete_sandboxes``).
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import Document
from app.providers.qdrant import KNOWLEDGE_COLLECTION, VectorStore
from app.services.guest_demo_service import CleanupReport

if TYPE_CHECKING:
    from app.workers.paper_worker import CycleOutcome

logger = structlog.get_logger(__name__)
_BATCH = 20


def purge_guest_vectors(
    session: Session, organization_ids: list[uuid.UUID], *, store: VectorStore
) -> int:
    """Delete every vector point of the sandboxes' documents. Raises if the store fails.

    Runs before any row is deleted, so a store outage leaves the sandbox (and its document
    ids) in place for the next pass instead of orphaning vectors.
    """
    documents = session.execute(
        select(Document.id, Document.organization_id, Document.user_id).where(
            Document.organization_id.in_(organization_ids)
        )
    ).all()
    for document_id, organization_id, user_id in documents:
        store.delete_document_points(
            KNOWLEDGE_COLLECTION,
            document_id=document_id,
            organization_id=organization_id,
            user_id=user_id,
            keep_ids=set(),
        )
    return len(documents)


def sweep_expired(
    session: Session, settings: Settings, *, store: VectorStore, limit: int = _BATCH
) -> CleanupReport:
    """Delete up to ``limit`` expired sandboxes in the caller's transaction (caller commits)."""
    from app.services.guest_demo_service import delete_sandboxes, expired_sandbox_ids

    ids = expired_sandbox_ids(session, limit=limit)
    return delete_sandboxes(
        session, ids, vector_purger=lambda s, org_ids: purge_guest_vectors(s, org_ids, store=store)
    )


def _sweep_each_in_own_transaction(
    session: Session, *, store: VectorStore, limit: int = _BATCH
) -> tuple[CleanupReport, int]:
    """Delete expired sandboxes, one transaction each, and count the ones that failed.

    A sandbox that cannot be deleted is rolled back and left for the next pass; it does not
    hold back the others.
    """
    from app.services.guest_demo_service import delete_sandboxes, expired_sandbox_ids

    organizations = rows = purged = failed = 0
    for organization_id in expired_sandbox_ids(session, limit=limit):
        try:
            report = delete_sandboxes(
                session,
                [organization_id],
                vector_purger=lambda s, org_ids: purge_guest_vectors(s, org_ids, store=store),
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            failed += 1
            # Never include exception text: DB errors can carry credentials/SQL.
            logger.error(
                "guest_demo_cleanup_failed",
                error=type(exc).__name__,
                organization_id=str(organization_id),
            )
            continue
        organizations += report.organizations_deleted
        rows += report.rows_deleted
        purged += report.vector_documents_purged
    return CleanupReport(organizations, rows, purged), failed


class GuestDemoCleanupCycle:
    """Worker auxiliary: one sweep per call. Never raises; reports an outcome."""

    def __init__(
        self,
        settings: Settings,
        *,
        session_factory: Callable[[], Session] | None = None,
        store: VectorStore | None = None,
    ) -> None:
        self.settings = settings
        self._session_factory = session_factory
        self._store = store
        self._stop = threading.Event()

    def request_stop(self) -> None:
        self._stop.set()

    def __call__(self) -> CycleOutcome:
        from app.workers.paper_worker import CycleOutcome

        if self._stop.is_set():
            return CycleOutcome("stopped")
        if not self.settings.guest_demo_enabled:
            return CycleOutcome("disabled")
        try:
            factory = self._session_factory
            if factory is None:
                from app.db.session import get_session_factory

                factory = get_session_factory()
            store = self._store or default_vector_store(self.settings)
            with factory() as session:
                report, failed = _sweep_each_in_own_transaction(session, store=store)
            logger.info(
                "guest_demo_cleanup",
                organizations=report.organizations_deleted,
                rows=report.rows_deleted,
                vector_documents=report.vector_documents_purged,
                failed=failed,
            )
            if failed:
                return CycleOutcome("failed")
            return CycleOutcome("ok" if report.organizations_deleted else "idle")
        except Exception as exc:
            # Never include exception text: DB errors can carry credentials/SQL.
            logger.error("guest_demo_cleanup_failed", error=type(exc).__name__)
            return CycleOutcome("failed")


def default_vector_store(settings: Settings) -> VectorStore:
    from app.providers.factory import resolve_providers

    return resolve_providers(settings).vector_store


def main() -> int:
    outcome = GuestDemoCleanupCycle(get_settings())()
    print(f"guest demo cleanup: {outcome.status}")
    return 1 if outcome.status == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
