"""Journal notes, memory, lessons, alerts and the sample Knowledge base for the guest demo.

Knowledge documents are written straight to ``documents`` / ``chunks`` (no usage event, no
indexing job), with ``uri = "guest-demo-seed://<slug>"`` so uploads can be told apart. They are
indexed only when the configured providers need no network (mock embeddings and the in-process
vector store, i.e. local or test settings); otherwise they stay un-indexed and no job is queued,
so no embedding call can ever be triggered for a guest sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.guest_sandbox import GUEST_SEED_SOURCE
from app.core.provider_policy import provider_fail_closed
from app.db.agent_memory import AgentMemoryNoteRow
from app.db.models import (
    Chunk,
    Document,
    KnowledgeIndexingJob,
    LessonCandidate,
    PaperValidationAlert,
    TradeJournal,
)
from app.providers.embedding_dimensions import resolve_embeddings_dimensions
from app.providers.embeddings import MockEmbeddingsProvider, vector_space_model
from app.providers.factory import should_use_qdrant
from app.providers.qdrant import KNOWLEDGE_COLLECTION, VectorPoint, get_process_vector_store
from app.rag.indexing import observation_metadata
from app.rag.text_processing import (
    chunk_text,
    compute_source_hash,
    compute_text_hash,
    estimate_token_count,
    stable_chunk_id,
)
from app.schemas.agent_memory import MemoryNoteCategory, MemoryNoteSource, MemoryNoteStatus
from app.schemas.common import (
    AlertDeliveryChannel,
    AlertDeliveryStatus,
    DocumentSourceType,
    LessonCandidateStatus,
    LessonSourceType,
    PaperAlertSeverity,
    PaperAlertSource,
    PaperAlertType,
    StrategyId,
    TradeDirection,
    TradeResult,
)
from app.schemas.rag import ChunkMetadata
from app.services.guest_demo_seed_common import SeedContext, StrategyHandle

PLAYBOOK_TEXT = """Sample playbook (fictional, for the demo)

D-line: trade the reaction at the daily D-line level. Enter after a candle closes back through
the line, put the stop beyond the rejection wick, take half off at 1R and a quarter at 2R, and
trail the rest after moving the stop to breakeven.

Nested: only trade with the higher-timeframe trend. Wait for the nested pullback to finish and
for the nested structure to break in the trend direction before entering.

SFP (swing failure pattern): the wick takes a key level and the candle closes back inside. Enter
on the reclaim close with the stop beyond the sweep extreme. Skip the setup if the level was
swept twice in the last hour.

Review every trade the same day: what was the plan, was it followed, what would you change."""

RISK_RULES_TEXT = """Sample risk rules (fictional, for the demo)

Account cap: at most 8 trades per day across the whole account. Bot cap: at most 4 trades per
day for the bot, never above the account cap. The two caps are separate and both apply.

Risk per trade stays small: about 0.5 percent for the bot and at most 1 percent by hand.
Stop trading for the day after the daily loss limit is reached. After two losses in a row, stop
and review before the next trade. Never add to a losing position and never move a stop further
away. Leverage is a tool for margin, not a way to raise risk: size from the stop distance."""

_JOURNAL: tuple[
    tuple[
        str,
        str,
        TradeDirection,
        StrategyId,
        TradeResult,
        Decimal,
        str,
        str,
        list[str],
        list[str],
        str,
        str,
    ],
    ...,
] = (
    (
        "BTCUSDT",
        "30m",
        TradeDirection.SHORT,
        StrategyId.D_LINE,
        TradeResult.WIN,
        Decimal("182.40"),
        "Daily D-line rejection with a clean close back through the line.",
        "Took half at 1R, stop to breakeven, runner trailed out.",
        ["d-line", "followed-plan"],
        [],
        "Patience at the level paid off.",
        "Keep waiting for the close, not the touch.",
    ),
    (
        "ETHUSDT",
        "15m",
        TradeDirection.LONG,
        StrategyId.NESTED_CONTINUATION,
        TradeResult.LOSS,
        Decimal("-54.10"),
        "Nested pullback in an uptrend.",
        "Stopped out when the nested low failed.",
        ["nested"],
        ["early-entry"],
        "Entered before the nested break confirmed.",
        "Wait for the nested structure break before entering.",
    ),
    (
        "BTCUSDT",
        "15m",
        TradeDirection.LONG,
        StrategyId.SFP,
        TradeResult.WIN,
        Decimal("96.75"),
        "SFP of the daily low, reclaim close on the 15m.",
        "Target hit at 2R.",
        ["sfp"],
        [],
        "Level was clean and tested twice.",
        "Only trade levels with at least two tests.",
    ),
    (
        "HYPEUSDT",
        "30m",
        TradeDirection.LONG,
        StrategyId.MANUAL_REVIEW,
        TradeResult.LOSS,
        Decimal("-71.30"),
        "Breakout attempt without a retest.",
        "Chased the move and was stopped.",
        ["manual", "fomo"],
        ["fomo", "chasing"],
        "Chased after a missed entry.",
        "No entry more than 0.3 percent away from the plan.",
    ),
    (
        "ZECUSDT",
        "1h",
        TradeDirection.SHORT,
        StrategyId.D_LINE,
        TradeResult.WIN,
        Decimal("131.20"),
        "D-line rejection after a three-day run-up.",
        "Scaled out into the move.",
        ["d-line"],
        [],
        "Good risk-reward, small size.",
        "Keep size small on thin markets.",
    ),
    (
        "ETHUSDT",
        "1h",
        TradeDirection.LONG,
        StrategyId.NESTED_CONTINUATION,
        TradeResult.WIN,
        Decimal("88.00"),
        "Trend continuation after a shallow pullback.",
        "Two targets hit, runner stopped at breakeven.",
        ["nested"],
        [],
        "Followed the plan end to end.",
        "Same process next time.",
    ),
)

_MEMORY = (
    (
        "I prefer to take half off at the first target and move the stop to breakeven.",
        MemoryNoteCategory.PREFERENCE,
        MemoryNoteStatus.CONFIRMED,
        MemoryNoteSource.MANUAL,
    ),
    (
        "I usually trade worse in the hour after a losing trade, so I step away for 30 minutes.",
        MemoryNoteCategory.HABIT,
        MemoryNoteStatus.CONFIRMED,
        MemoryNoteSource.MANUAL,
    ),
    (
        "Never take an SFP setup when the level was swept twice within an hour.",
        MemoryNoteCategory.RULE,
        MemoryNoteStatus.CONFIRMED,
        MemoryNoteSource.USER_COMMAND,
    ),
    (
        "D-line trades on ZEC have been weaker than on BTC and ETH.",
        MemoryNoteCategory.INSIGHT,
        MemoryNoteStatus.PENDING,
        MemoryNoteSource.AGENT_PROPOSAL,
    ),
)

_LESSONS = (
    (
        "exiting_winners_early",
        "Exiting winners too early: the runner was closed before the trail.",
        LessonCandidateStatus.PENDING_REVIEW,
    ),
    (
        "early_entry",
        "Entering before the confirmation candle closes cost two stops this month.",
        LessonCandidateStatus.PENDING_REVIEW,
    ),
    (
        "green_day_protection",
        "Stop after the daily target unless the setup is A+.",
        LessonCandidateStatus.ACCEPTED,
    ),
    (
        "one_loss_stop",
        "End the session after the first full stop loss.",
        LessonCandidateStatus.ACCEPTED,
    ),
)

_ALERTS = (
    (
        PaperAlertType.PAPER_TRADE_CLOSED,
        PaperAlertSeverity.INFO,
        "Demo bot closed a BTC short for +1.4R (synthetic sample).",
        2,
    ),
    (
        PaperAlertType.STOP_HIT,
        PaperAlertSeverity.WARNING,
        "Demo bot stop hit on an ETH long (synthetic sample).",
        5,
    ),
    (
        PaperAlertType.OVERTRADING_WARNING,
        PaperAlertSeverity.WARNING,
        "Three trades today: slow down and protect the green day (synthetic sample).",
        9,
    ),
    (
        PaperAlertType.DAILY_LOSS_LOCK_WARNING,
        PaperAlertSeverity.CRITICAL,
        "Daily loss limit is 80 percent used (synthetic sample).",
        20,
    ),
)


@dataclass(frozen=True, slots=True)
class ContentCounts:
    journal_entries: int
    memory_notes: int
    lessons: int
    alerts: int
    knowledge_documents: int
    knowledge_indexed: bool


def seed_content(ctx: SeedContext, handles: dict[str, StrategyHandle]) -> ContentCounts:
    _seed_journal(ctx)
    _seed_memory(ctx)
    _seed_lessons(ctx, handles)
    _seed_alerts(ctx, handles)
    documents, indexed = _seed_knowledge(ctx)
    ctx.session.flush()
    return ContentCounts(
        len(_JOURNAL), len(_MEMORY), len(_LESSONS), len(_ALERTS), documents, indexed
    )


def _seed_journal(ctx: SeedContext) -> None:
    for number, row in enumerate(_JOURNAL):
        (
            symbol,
            tf,
            direction,
            strategy,
            result,
            pnl,
            entry,
            exit_,
            tags,
            mistakes,
            lessons,
            rule,
        ) = row
        at = ctx.now - timedelta(days=3 + number * 4, hours=2)
        ctx.session.add(
            TradeJournal(
                id=ctx.uid("journal-entry", number),
                organization_id=ctx.organization_id,
                user_id=ctx.user_id,
                symbol=symbol,
                timeframe=tf,
                direction=direction,
                strategy_id=strategy,
                entry_rationale=entry,
                exit_rationale=exit_,
                emotions=["calm"] if result is TradeResult.WIN else ["frustrated"],
                mistakes=mistakes,
                lessons=lessons,
                improvement_rule=rule,
                result=result,
                pnl=pnl,
                stress_score=3 if result is TradeResult.WIN else 6,
                tags=tags,
                screenshot_refs=[],
                created_at=at,
                updated_at=at,
            )
        )


def _seed_memory(ctx: SeedContext) -> None:
    for number, (text, category, status, source) in enumerate(_MEMORY):
        at = ctx.now - timedelta(days=2 + number * 5)
        confirmed = status is MemoryNoteStatus.CONFIRMED
        ctx.session.add(
            AgentMemoryNoteRow(
                id=ctx.uid("memory-note", number),
                organization_id=ctx.organization_id,
                user_id=ctx.user_id,
                text=text,
                category=category.value,
                status=status.value,
                source=source.value,
                reviewed_at=at if confirmed else None,
                created_at=at,
                updated_at=at,
            )
        )


def _seed_lessons(ctx: SeedContext, handles: dict[str, StrategyHandle]) -> None:
    for number, (mistake, text, status) in enumerate(_LESSONS):
        accepted = status is LessonCandidateStatus.ACCEPTED
        ctx.session.add(
            LessonCandidate(
                id=ctx.uid("lesson", number),
                organization_id=ctx.organization_id,
                user_id=ctx.user_id,
                source_type=(
                    LessonSourceType.HUMAN_VS_SYSTEM if accepted else LessonSourceType.JOURNAL
                ).value,
                lesson_text=text,
                mistake_type=mistake,
                severity="high" if accepted else "medium",
                status=status.value,
                related_strategy_id=handles["dl_btc"].strategy_id,
                reviewer_notes="Reviewed in the demo walkthrough (synthetic)."
                if accepted
                else None,
                reviewed_at=ctx.now - timedelta(days=3) if accepted else None,
                analysis_metadata={"synthetic": True, "source": GUEST_SEED_SOURCE},
            )
        )


def _seed_alerts(ctx: SeedContext, handles: dict[str, StrategyHandle]) -> None:
    for number, (kind, severity, message, hours) in enumerate(_ALERTS):
        at = ctx.now - timedelta(hours=hours)
        alert_id = ctx.uid("alert", number)
        ctx.session.add(
            PaperValidationAlert(
                id=alert_id,
                organization_id=ctx.organization_id,
                user_id=ctx.user_id,
                alert_type=kind,
                severity=severity,
                message=message,
                strategy_id=handles["dl_btc"].strategy_id,
                dedup_key=f"guest-demo-seed:{alert_id}",
                metadata_json={
                    "source": PaperAlertSource.PAPER_VALIDATION_RUNTIME.value,
                    "synthetic": True,
                },
                # In-app only: nothing is delivered outside the app.
                delivery_status=AlertDeliveryStatus.DISABLED,
                delivery_channel=AlertDeliveryChannel.IN_APP,
                created_at=at,
                updated_at=at,
            )
        )


def offline_indexing_available(ctx: SeedContext) -> bool:
    """True only when embeddings are the local mock and the vector store is in-process."""
    settings = ctx.settings
    if provider_fail_closed(settings) or should_use_qdrant(settings):
        return False
    # Decided from settings alone: building the real providers could open a connection.
    return settings.provider_mode.strip().lower() == "mock" or not settings.openai_api_key.strip()


def _seed_knowledge(ctx: SeedContext) -> tuple[int, bool]:
    offline = offline_indexing_available(ctx)
    docs = (
        (
            "playbook",
            "Sample playbook: D-line, Nested and SFP",
            DocumentSourceType.TRADING_PLAYBOOK,
            PLAYBOOK_TEXT,
            "playbook",
        ),
        (
            "risk-rules",
            "Sample risk rules",
            DocumentSourceType.RISK_POLICY,
            RISK_RULES_TEXT,
            "risk",
        ),
    )
    for slug, title, source_type, text, tag in docs:
        document = _store_document(ctx, slug, title, source_type, text, tag)
        if offline:
            _index_offline(ctx, document)
    return len(docs), offline


def _store_document(
    ctx: SeedContext, slug: str, title: str, source_type: DocumentSourceType, text: str, tag: str
) -> Document:
    document = Document(
        id=ctx.uid("document", slug),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        source_type=source_type,
        title=title,
        uri=f"{GUEST_SEED_SOURCE}://{slug}",
        source_hash=compute_source_hash(
            title=title,
            text=text,
            source_type=source_type.value,
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
        ),
        version=1,
        tags=[tag],
        created_at=ctx.now - timedelta(days=5),
        updated_at=ctx.now - timedelta(days=5),
    )
    ctx.session.add(document)
    ctx.session.flush()
    for ordinal, content in enumerate(chunk_text(text)):
        text_hash = compute_text_hash(content)
        meta = ChunkMetadata(
            title=title, source_type=source_type, risk_tag="risk" if tag == "risk" else None
        )
        ctx.session.add(
            Chunk(
                id=stable_chunk_id(document.id, ordinal, text_hash),
                document_id=document.id,
                organization_id=ctx.organization_id,
                user_id=ctx.user_id,
                ordinal=ordinal,
                content=content,
                token_count=estimate_token_count(content),
                text_hash=text_hash,
                embedding_ref=None,
                chunk_metadata=meta.model_dump(mode="json"),
            )
        )
    ctx.session.flush()
    return document


def _index_offline(ctx: SeedContext, document: Document) -> None:
    """Index with mock embeddings into the in-process store, like a finished indexing job."""
    store = get_process_vector_store()
    embeddings = MockEmbeddingsProvider(dimensions=resolve_embeddings_dimensions(ctx.settings))
    chunks = list(
        ctx.session.scalars(
            select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal)
        )
    )
    job = KnowledgeIndexingJob(
        id=ctx.uid("indexing-job", document.id),
        document_id=document.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        document_version=document.version,
        source_hash=document.source_hash,
        operation="upsert",
        status="ready",
        attempts=1,
        available_at=ctx.now,
    )
    ctx.session.add(job)
    document.indexing_generation = job.id
    result = embeddings.embed_with_metadata([c.content for c in chunks])
    points = []
    for chunk, vector in zip(chunks, result.vectors, strict=True):
        point_id = str(ctx.uid("point", chunk.id))
        chunk.embedding_ref = point_id
        points.append(
            VectorPoint(
                point_id,
                vector,
                {
                    "chunk_id": str(chunk.id),
                    "document_id": str(document.id),
                    "organization_id": str(ctx.organization_id),
                    "user_id": str(ctx.user_id),
                    "generation": str(job.id),
                    "source_hash": document.source_hash,
                    "document_version": document.version,
                    "embedding_model": vector_space_model(result),
                    **chunk.chunk_metadata,
                },
            )
        )
    store.upsert(KNOWLEDGE_COLLECTION, points)
    document.ingestion_metadata = observation_metadata(
        None, job, len(chunks), backend=store.name, fallback=result.fallback_used
    )
