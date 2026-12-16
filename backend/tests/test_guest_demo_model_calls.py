"""Guest demo sandbox: no write reaches a model, and sample data stays out of shared counts.

While the demo agent is off (the default), a guest's journal, note, lesson, strategy,
Knowledge and attachment writes store their content but never lead to an embeddings or LLM
call: not in the request, and not later through the Knowledge indexing worker. Queries that
run across organizations (indexing queue counts, the worker's open-trade scan, the account
equity stop sweep) leave sandboxes out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.core.guest_sandbox import (
    GUEST_AGENT_DISABLED_CODE,
    GUEST_INDEXING_OFF_CODE,
    GuestDemoAgentDisabledError,
    ensure_guest_model_calls_allowed,
    guest_model_calls_off,
)
from app.db.models import Document, ExecutionAccount, JournalTrade, KnowledgeIndexingJob
from app.db.risk_policy import RiskPolicyBreakerState
from app.providers.embeddings import MockEmbeddingsProvider
from app.providers.qdrant import InMemoryVectorStore
from app.rag.indexing import IndexingRunner
from app.schemas.rag import RagQuery
from app.services.rag_service import build_rag_service
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env
from tests.test_guest_demo_agent_off import model_spy  # noqa: F401  (fixture)

EMBED = "MockEmbeddingsProvider.embed_with_metadata"


@pytest.fixture
def off() -> Iterator[Env]:
    yield from _make_env(guest_demo_agent_enabled=False, guest_demo_upload_max_count=50)


def _org(body: dict[str, Any]) -> uuid.UUID:
    return uuid.UUID(body["organization"]["id"])


def _runner(env: Env) -> IndexingRunner:
    return IndexingRunner(
        env.factory,
        embeddings=MockEmbeddingsProvider(),
        vector_store=InMemoryVectorStore(),
        settings=env.settings,
    )


def _jobs(env: Env, org: uuid.UUID) -> list[tuple[str, str | None]]:
    with env.factory() as session:
        rows = session.execute(
            select(KnowledgeIndexingJob.status, KnowledgeIndexingJob.error_code).where(
                KnowledgeIndexingJob.organization_id == org,
                KnowledgeIndexingJob.operation == "upsert",
            )
        ).all()
    return [(str(status), code) for status, code in rows]


def _guest_writes(env: Env, headers: dict[str, str]) -> None:
    """Journal create/edit, notes, lessons, strategy, Knowledge and an attachment."""
    client = env.client

    def ok(response: Any) -> Any:
        assert response.status_code in {200, 201}, response.text
        return response.json()

    trade = ok(
        client.post(
            "/journal/trades",
            headers=headers,
            json={
                "symbol": "BTCUSDT",
                "timeframe": "4h",
                "direction": "long",
                "thesis": "Break and retest of the weekly level.",
            },
        )
    )
    trade_id = trade["id"]
    ok(
        client.patch(
            f"/journal/trades/{trade_id}",
            headers=headers,
            json={"notes": "Edited: waited for the retest this time."},
        )
    )
    ok(
        client.post(
            f"/journal/trades/{trade_id}/observations",
            headers=headers,
            json={"category": "emotional", "observation": "Calm at entry, impatient later."},
        )
    )
    entry = ok(
        client.post(
            "/journal/entries",
            headers=headers,
            json={
                "symbol": "ETHUSDT",
                "timeframe": "1h",
                "direction": "short",
                "entry_rationale": "Lower high under resistance.",
            },
        )
    )
    ok(
        client.patch(
            f"/journal/entries/{entry['id']}",
            headers=headers,
            json={"lessons": "Do not move the stop."},
        )
    )
    lesson = ok(
        client.post(
            "/lessons/candidates",
            headers=headers,
            json={"lesson_text": "Size down after two losses.", "mistake_type": "oversizing"},
        )
    )
    ok(client.patch(f"/lessons/candidates/{lesson['id']}/accept", headers=headers, json={}))
    ok(
        client.post(
            "/knowledge/documents",
            headers=headers,
            json={"source_type": "general_note", "title": "My notes"},
        )
    )
    upload = client.post(
        f"/journal/trades/{trade_id}/attachments",
        headers=headers,
        files={"file": ("chart.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")},
    )
    assert upload.status_code == 201, upload.text


def test_guest_writes_never_reach_a_model(off: Env, model_spy: list[str]) -> None:  # noqa: F811
    body = off.start_guest()
    org = _org(body)
    model_spy.clear()  # seeding indexes the sample playbook with the local mock only

    _guest_writes(off, off.headers(body))
    assert model_spy == []

    # The worker that embeds queued documents: nothing of the guest's is ever run.
    runner = _runner(off)
    for _ in range(6):
        runner.run_once(max_jobs=8)
        runner.reconcile_once(limit=8)
    assert model_spy == []

    jobs = _jobs(off, org)
    assert jobs, "the journal edits should have stored Knowledge documents"
    written = [job for job in jobs if job != ("ready", None)]  # seeded documents are ready
    assert written and all(job == ("failed", GUEST_INDEXING_OFF_CODE) for job in written)


def test_same_writes_are_embedded_for_a_real_organization(
    off: Env,
    model_spy: list[str],  # noqa: F811
) -> None:
    """Control: the spy fires and the worker does embed for an ordinary user."""
    ingest = off.client.post(
        "/knowledge/ingest",
        headers=off.sofien_headers(),
        json={"source_type": "general_note", "title": "real", "text": "my playbook"},
    )
    assert ingest.status_code == 200, ingest.text
    model_spy.clear()

    assert "ready" in _runner(off).run_once(max_jobs=8)

    assert EMBED in model_spy
    assert ("ready", None) in _jobs(off, SOFIEN_ORG)


def test_worker_skips_a_guest_job_queued_before_the_agent_was_switched_off(
    model_spy: list[str],  # noqa: F811
) -> None:
    for on in _make_env(guest_demo_agent_enabled=True):
        body = on.start_guest()
        org = _org(body)
        ingest = on.client.post(
            "/knowledge/ingest",
            headers=on.headers(body),
            json={"source_type": "general_note", "title": "mine", "text": "guest note body"},
        )
        assert ingest.status_code in {200, 201}, ingest.text
        assert ("pending", None) in _jobs(on, org)
        model_spy.clear()

        on.settings.guest_demo_agent_enabled = False  # the owner switches the agent off
        runner = _runner(on)
        assert runner.run_once(max_jobs=8) == ["skipped"]

        assert model_spy == []
        assert ("failed", GUEST_INDEXING_OFF_CODE) in _jobs(on, org)
        assert runner.queue_counts().get("failed") is None


def test_service_layer_refuses_guest_search_and_retry(off: Env, model_spy: list[str]) -> None:  # noqa: F811
    body = off.start_guest()
    org = _org(body)
    user = uuid.UUID(body["user"]["id"])
    model_spy.clear()
    with off.factory() as session:
        assert guest_model_calls_off(session, org, off.settings)
        assert not guest_model_calls_off(session, SOFIEN_ORG, off.settings)
        assert not guest_model_calls_off(session, None, off.settings)
        rag = build_rag_service(off.settings, session)
        with pytest.raises(GuestDemoAgentDisabledError) as refused:
            rag.search(RagQuery(query="risk", organization_id=org, user_id=user))
        assert refused.value.code == GUEST_AGENT_DISABLED_CODE
        document = session.scalar(select(Document.id).where(Document.organization_id == org))
        assert document is not None
        with pytest.raises(GuestDemoAgentDisabledError):
            rag.retry_indexing(document, organization_id=org, user_id=user)
        ensure_guest_model_calls_allowed(session, SOFIEN_ORG, off.settings)
        rag.search(RagQuery(query="risk", organization_id=SOFIEN_ORG, user_id=SOFIEN_USER))
    assert model_spy == [EMBED]  # only the ordinary user's search


def test_guest_jobs_do_not_count_in_the_indexing_queue(off: Env) -> None:
    """The worker reports ``degraded`` on any failed job; a sandbox's jobs are left out."""
    body = off.start_guest()
    _guest_writes(off, off.headers(body))
    assert ("failed", GUEST_INDEXING_OFF_CODE) in _jobs(off, _org(body))
    runner = _runner(off)

    assert runner.queue_counts() == {}

    ingest = off.client.post(
        "/knowledge/ingest",
        headers=off.sofien_headers(),
        json={"source_type": "general_note", "title": "real", "text": "my playbook"},
    )
    assert ingest.status_code == 200, ingest.text
    assert runner.queue_counts() == {"pending": 1}


def test_worker_scans_leave_guest_sandboxes_out(off: Env) -> None:
    from app.services.paper_exit_monitor import open_internal_paper_statement
    from app.services.risk_policy.equity_stop import _account_pairs, orphan_breaker_rows

    body = off.start_guest()
    org, user = _org(body), uuid.UUID(body["user"]["id"])
    now = datetime.now(UTC)

    def breaker(organization_id: uuid.UUID, account_id: uuid.UUID) -> RiskPolicyBreakerState:
        return RiskPolicyBreakerState(
            organization_id=organization_id,
            account_id=account_id,
            day_start_on=now.date(),
            day_start_balance=Decimal("1000"),
            equity_peak=Decimal("1000"),
            realized_pnl=Decimal("0"),
            unrealized_pnl=Decimal("0"),
            updated_at=now,
        )

    with off.factory() as session:
        guest_account = uuid.uuid4()
        session.add(
            ExecutionAccount(id=guest_account, organization_id=org, user_id=user, name="Sample")
        )
        session.flush()
        session.add(breaker(org, guest_account))
        session.add(breaker(org, uuid.uuid4()))  # orphan row in the sandbox
        session.add(breaker(SOFIEN_ORG, uuid.uuid4()))  # orphan row in a real organization
        session.commit()

        swept = {row[0] for row in _account_pairs(session)}
        assert org not in swept
        # The guest's own request (scoped to its organization) is unchanged.
        assert {row[0] for row in _account_pairs(session, org)} == {org}
        assert {row[0] for row in orphan_breaker_rows(session)} == {SOFIEN_ORG}

        open_guest = session.scalar(
            select(JournalTrade.id).where(
                JournalTrade.organization_id == org, JournalTrade.status == "OPEN"
            )
        )
        assert open_guest is not None  # the sandbox does hold open sample trades
        scanned = session.execute(open_internal_paper_statement()).all()
        assert all(row[0].organization_id != org for row in scanned)
        compiled = str(open_internal_paper_statement().compile())
        assert "is_guest_sandbox" in compiled
