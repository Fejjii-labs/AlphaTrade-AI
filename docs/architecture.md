# AlphaTrade architecture

AlphaTrade connects preparation, governed paper execution and review in a modular application. The web interface and Agent make the workflow understandable; application services preserve the facts and control actions.

**Source inspected:** main `8a18b35d`, November 30, 2026 (earlier sections were first written against `c5a46c99`, November 7). [Current status](current_status.md) separates implemented paths, supplied deployment observations and demonstrated behavior.

## At a glance

```mermaid
flowchart LR
  E["Market evidence<br/>public, source + freshness"] --> W["Watcher<br/>approved strategy rules"]
  W --> C["Candidate<br/>setup with evidence"]
  C --> P["Immutable plan<br/>entry, size, stop, targets"]
  P --> R{"Risk checks<br/>kill switch, caps, daily stop"}
  R -->|BLOCK is final| X["Refused and recorded"]
  R -->|allowed| V{"Venue"}
  V --> PP["Internal paper"]
  V --> BD["BloFin demo"]
  PP --> J["Journal<br/>fills, outcome, provenance"]
  BD --> J
  J --> L["Review and learning<br/>human-approved changes"]
  L -.->|new strategy version| W
  C -.->|alert| T["Telegram"]
```

Every arrow writes a record, so any trade can be traced back to the evidence and rule that produced it. Nothing on this path reaches a real-money venue.

## Real money is refused in layers

```mermaid
flowchart TD
  Env["Environment variables"] --> L1["1. Settings load<br/>paper_safety: EXECUTION_MODE=paper,<br/>ENABLE_REAL_TRADING=false, trade_live refused"]
  L1 --> L2["2. Settings.real_trading_enabled<br/>always false"]
  L2 --> L3["3. Credential release<br/>execution_credentials: demo mode, demo host,<br/>staging capability pin"]
  L3 --> L4["4. BloFin client<br/>assert_demo_host on construction"]
  L4 --> L5["5. Demo order submit<br/>_assert_safe before every order"]
  L5 --> Demo["BloFin demo venue only"]
  L1 -.->|fails| Stop1["Process does not start"]
  L3 -.->|fails| Stop2["Secrets stay sealed"]
  L4 -.->|fails| Stop3["Client refuses"]
  L5 -.->|fails| Stop4["Order refused"]
```

Each layer checks again on its own, so a single misconfiguration or bypassed caller cannot reach a live order path. Sources: [paper safety](../backend/src/app/core/paper_safety.py), [settings](../backend/src/app/core/config.py), [execution credentials](../backend/src/app/core/execution_credentials.py), [exchange safety](../backend/src/app/core/exchange_safety.py), [demo execution](../backend/src/app/providers/exchange/blofin_execution.py).

## System architecture and external dependencies

![System architecture and external dependencies](diagrams/system-architecture.svg)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart LR
  Browser["Trader's browser"] -->|loads application| Web["Next.js frontend on Vercel"]
  Browser -->|authenticated HTTPS API calls| API["FastAPI on Render"]
  Worker["Independent paper worker on Render"] -->|shared durable records| PG["PostgreSQL"]
  API -->|application transactions| PG
  API -->|denylist, rate limits, optional market cache| Redis["Redis"]
  API -->|knowledge indexing and vector search| Qdrant["Qdrant"]
  API -->|conversation and embeddings| AI["Configured LLM and embedding providers"]
  API -->|read public evidence| Binance["Binance USD-M: primary evidence"]
  Worker -->|read public evidence| Binance
  API -.->|configured whole-source failover| Bybit["Bybit USDT perpetual: secondary evidence"]
  Worker -.->|configured whole-source failover| Bybit
  Worker -->|separately armed delivery and interaction| Telegram["Telegram"]
  API -->|account context reads| BloFin["BloFin demo venue"]
  API -.->|owner-confirmed manual demo dispatcher| BloFin
  Worker -.->|separately armed governed demo dispatcher| BloFin
```

</details>

Arrows describe requests and dependencies, not a claim that every provider is currently healthy. The browser calls the API directly through its configured public API origin. The Next.js server serves the interface; it is not the trading engine or a required proxy for every API call. Server rendering may also use the configured backend origin.

[render.yaml](../render.yaml) defines the FastAPI web service and one independent paper worker, both using the backend image. The worker runs `python -m app.workers.paper_worker`; it supervises Watcher and Telegram with independent authority and health state. It does not run inside a Next.js request. API and worker coordinate through PostgreSQL records, leases and fences. The Blueprint supplies connection settings for data services rather than provisioning their whole inventory.

When `PAPER_EXIT_MONITOR_ENABLED` is true and the worker is not the disarmed staging process, that same worker also runs an internal-paper stop/target exit component. A disarmed worker does not attach it and does not open PostgreSQL or public candles, even if the flag is true. Live trades read the same public perpetual candles the live watcher uses for that evidence identity. Gapped, stale, or leading-gap candles are refused. A worker clock that disagrees with database `now()` refuses the cycle. A crossing 24 hours or older is a journaled backfill and does not move the breakers; a losing backfill alerts and arms the kill switch instead. A losing close younger than 24 hours whose bar is older than the paper loss cooldown or one candle does not move those breakers either; it arms the same kill switch (AT-ADR-128). The enabled flag defaults false, production refuses it, and the blueprint does not set it. Dry-run defaults true: removing `PAPER_EXIT_MONITOR_DRY_RUN` does not close trades. A live close requires that variable set to false. Arming also refuses when the worker cycle is longer than the smallest configured strategy timeframe; the after-loss cooldown no longer gates arming (AT-ADR-152). The same gates refuse the autonomous loops. The worker writes a heartbeat each cycle; `GET /health/paper-worker` reports a stale or missing worker or exit-monitor heartbeat and, when armed, sends one deduped Telegram page per gap. Repeated `degraded_repeat`, clock-skew, and arming-refusal conditions stay in structured logs and health JSON only. A refused arming is visible on `GET /health` and `GET /health/paper-worker`, and the exit-monitor thread has its own heartbeat. Kill-switch activations from every source page Telegram in the same redacted form. See [paper exit monitor](paper_exit_monitor.md).

Redis supports applicable security and caching functions; it is not the trade ledger. Qdrant serves knowledge indexing/search. The current Agent's default retrieval reads SQL chunks lexically; the Qdrant edge belongs to the knowledge service, not every conversational turn. No worker-to-LLM or worker-to-Qdrant dependency is asserted merely because provider settings exist in its template.

### Inside the paper worker

```mermaid
flowchart TB
  Sup["PaperWorkerSupervisor<br/>python -m app.workers.paper_worker"]
  Sup --> Watcher["watcher · 15 s<br/>scan, Candidates, paper or demo continuation"]
  Sup --> Tg["telegram · 15 s<br/>projection outbox, polling"]
  Sup -.-> Exit["exit_monitor · 15 s<br/>internal paper stop/target, equity stop sweep"]
  Sup -.-> Snap["demo_snapshot · 45 s<br/>BloFin demo account mirror"]
  Sup -.-> Act["activity · 60 s<br/>BloFin demo activity"]
  Sup -.-> Idx["indexing<br/>knowledge jobs"]
  Sup --> Dog["memory watchdog<br/>soft RSS limit, clean exit 75"]
  Watcher --> PG[("PostgreSQL<br/>leases, fences, records")]
  Tg --> PG
  Exit --> PG
  Snap --> PG
```

Each component has its own thread, health record and failure counter, and gets its own copy of the settings, so a Telegram failure cannot change Watcher authority. Dashed components attach only when their own flag is on. Intervals are defaults.

BloFin account sync is a read path. Manual demo submission belongs to the API's owner-confirmed capability; strategy-driven governed demo continuation belongs to a separately armed worker path. Telegram notification receipt is independent of either execution venue. [Hosting and operational detail](deployment.md).

## Setup detection to authorization, execution and Journal

![Governed strategy and manual-demo workflow](diagrams/governed-workflow.svg)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
  Evidence["Fresh, source-identified<br/>finalized evidence"] --> Detect["Supported deterministic<br/>strategy detection"]
  Strategy["Approved compiled<br/>strategy version"] --> Detect
  Detect --> Setup{"Confirmed setup?"}
  Setup -->|no| Observe["Observe / no setup / unavailable"]
  Setup -->|yes| Candidate["Candidate + assessment lineage"]
  Candidate --> Eligibility["Eligibility + preliminary risk"]
  Eligibility -->|allowed| Plan["Immutable plan<br/>Exact revision + hash"]
  Eligibility -->|refused| Refused["Record refusal<br/>No new entry"]
  Plan --> Authority["Exact authorization<br/>User or armed worker"]
  Authority --> Gates{"Current execution<br/>gates pass?"}
  Gates -->|no| Refused
  Gates -->|yes| Command["Durable command<br/>Reservations + fencing"]
  Command --> Venue{"Authorized venue"}
  Venue -->|internal paper| Sim["Simulated fill<br/>Recorded execution basis"]
  Venue -->|gated strategy demo| Native["BloFin demo dispatch<br/>Native evidence reads"]
  Manual["Separate owner preview<br/>BTC MARKET demo test"] --> ManualPlan["Manual immutable plan<br/>No strategy or Candidate"]
  ManualPlan --> Owner["Owner confirms<br/>Exact revision + hash"]
  Owner --> ManualGates{"Manual demo<br/>gates pass?"}
  ManualGates -->|no| Refused
  ManualGates -->|yes| ManualCommand["Manual durable command<br/>Reservations + fencing"]
  ManualCommand --> Native
  Sim --> Journal["Journal: plan, provenance<br/>Recorded fill facts"]
  Native -->|verified fill facts| Journal
  Native --> Hold["Uncertain / partial / failed protection<br/>Operator hold"]
  Journal --> Review["Review + analytics<br/>Outcome only when recorded"]
```

</details>

A **Candidate** is an opportunity with evidence, not an order. Eligibility can refuse before a plan is created. The plan fixes semantic terms, and authorization binds its revision/hash. Execution rechecks current conditions; earlier eligibility or approval cannot override the kill switch or grant fresh authority to a stale plan. The prospective **gross allocation-weighted 1R floor** is implemented in [planned reward/risk](../backend/src/app/services/planned_reward_risk.py). Historical plans remain readable without being rewritten to meet today's policy.

The diagram combines supported entry paths while retaining their origins. In [AutomatedPaperLoop](../backend/src/app/services/automated_paper_loop.py), an explicitly armed worker continues an eligible confirmed setup through plan creation, exact authorization, deterministic execution and an internal fill. The worker can instead select the separately governed demo loop. Current SFP structural detection/research does **not** supply an authorized SFP execution plan; a detected SFP is not automatically tradable.

The [manual demo service](../backend/src/app/services/manual_demo_service.py) is a different origin: a staging-only, default-off owner capability for BTCUSDT MARKET, one 100% target, existing cross/NET/1x posture and bounded confirmation. It creates no fictional setup or Candidate. Its exposure counts for risk, while its Journal provenance is excluded from strategy validation and learning attribution.

Internal fills are simulation facts. Native demo order acknowledgment is insufficient: the venue path must read identity-linked fills and verify stop/target protection. Durable client identity, atomic reservations and fencing reduce duplicate/stale dispatch risks. Uncertain entry/cancellation POSTs are not blindly retried. Manual demo exit/PnL/funding reconciliation and repeat-entry release are incomplete; an OPEN Journal row or absent protection order cannot prove a close. [Manual acceptance](manual_blofin_demo_acceptance.md) · [Demo lifecycle](governed_demo_lifecycle.md).

### Source map for execution arrows

| Connection | Implementation |
| --- | --- |
| Evidence and detection | [Canonical evidence service](../backend/src/app/evidence_pipeline/service.py), [Strategy Brain](../backend/src/app/strategy_brain/), [Watcher](../backend/src/app/workers/watcher_paper.py). |
| Candidate publication | [Lifecycle](../backend/src/app/signal_fusion/lifecycle.py). |
| Immutable plan and authorization | [Canonical plan service](../backend/src/app/services/canonical_trade_plan.py), [ApprovalService](../backend/src/app/services/approval_service.py). |
| Risk, reservation and execution | [ExecutionService](../backend/src/app/services/execution_service.py), [risk engine](../backend/src/app/services/risk/engine.py), [venue dispatcher](../backend/src/app/services/venue_submit_dispatcher.py). |
| Paper/Journal continuation | [AutomatedPaperLoop](../backend/src/app/services/automated_paper_loop.py), [canonical runtime](../backend/src/app/runtime/canonical.py). |
| Governed native demo | [Demo loop](../backend/src/app/services/governed_blofin_demo.py), [native provider](../backend/src/app/providers/exchange/governed_blofin.py). |

## Agent conversation, grounding and human confirmation

![Agent conversation with separate retrieval, tools and confirmation](diagrams/agent-grounding.svg)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
  User["Message or reviewed voice transcript"] --> Scope["Authenticate and scope conversation"]
  Scope --> Route["Deterministic intent and typed action registry"]
  Route --> Reads["Scoped read tools<br/>Strategy / Journal / portfolio / market"]
  Route --> Lexical["Default Agent retrieval<br/>Bounded SQL lexical search"]
  Docs["PostgreSQL documents and chunks"] --> Lexical
  Reads --> Facts["Recorded facts + source references<br/>Missing evidence"]
  Lexical --> Facts
  Facts --> Model["ModelRouter<br/>Bounded synthesis when applicable"]
  Facts --> Reply["Visible reply and Stored evidence"]
  Model --> Reply
  Route --> Draft["Typed structured draft when supported"]
  Draft --> Decision{"Separate Confirm or Reject request"}
  Decision -->|confirm| Validate["Revalidate ownership + hash<br/>Expected state + action gates"]
  Validate --> Domain["Existing domain service<br/>Additional execution risk gates"]
  Decision -->|reject| Rejected["Persist rejection"]
  Import["Explicitly saved knowledge content"] --> Index["Knowledge ingestion<br/>Configured embeddings"]
  Index --> Docs
  Index --> Qdrant["Qdrant vector index"]
  Qdrant --> Search["Knowledge search and legacy graph retrieval"]
```

</details>

[The `/agent/turns` composition root](../backend/src/app/api/routes/interactive_agent.py) injects the canonical market reader and conversational responder, but no vector retriever. [Default retrieval](../backend/src/app/interactive_agent/retrieval.py) scans at most 200 scoped SQL chunks and returns five hits by default. An optional injected vector adapter exists; returned hits must be reloaded from scoped SQL before presentation. This is distinct from [RagService](../backend/src/app/services/rag_service.py), which embeds and indexes saved knowledge and supports vector search/legacy graph retrieval.

The Agent reads exact recorded trade/assessment lineage for historical questions rather than substituting a current forming setup. It distinguishes planned targets, Journal projections, actual fills and verified protection. Current policy comparisons come from deterministic application policy, not a retrieved playbook. Analytics, Daily Review, learning-status reads and execution explanation can use deterministic replies rather than model prose. Missing facts remain explicit. [Agent workflow](agent_workflow.md) · [Retrieval](rag_system.md).

The conversational responder requests `GENERAL_AGENT_SYNTHESIS` through ModelRouter, whose Tier A default is `gpt-6.1-sol`. Base (`LLM_MODEL`) and Tier B default to `gpt-6-luna`; embedding default is `text-embedding-3-small`. These are configuration defaults, not observed deployed model identities. Local mock providers and hosted fail-closed providers have different policies. The earlier LangGraph `/chat/message` path remains a compatibility surface.

Sending a turn stores conversation records and supported drafts; it does not apply the proposed domain mutation. Confirm/Reject are separate requests. Confirmation revalidates ownership, exact content and action-specific state, then calls the supported domain service. A knowledge-save confirmation does not authorize trading; strategy drafting does not confer canonical lifecycle approval. Browser dictation/playback uses the same text flow; backend voice/image-analysis contracts remain unimplemented.

## The demo bot's strategy loop

```mermaid
flowchart TD
  subgraph Worker["Paper worker (one process, separate threads)"]
    Scan["Watcher cycle, about every 60 s<br/>every enabled strategy × coin"] --> Closed{"New closed candle<br/>on this chart?"}
    Closed -->|no| Track["Track forming setups<br/>(watch / partial match)"]
    Closed -->|yes| Detect["Detector: Nested · D-line · SFP"]
    Detect -->|confirmed| Gates["Rules: stage N2+, min stop, R:R, fees vs risk,<br/>kill switch, daily stop, one position per coin"]
    Gates -->|refused| Why["Record the reason<br/>(Strategies → why not traded)"]
    Gates -->|allowed| Fresh["Fresh price read for the fill"]
    Fresh --> Send["BloFin demo: market entry<br/>+ backup stop (reduce-only)"]
    Exit["Exit manager, every few seconds"] --> Ladder["TP1 / TP2 / TP3 / trailed runner<br/>stop only tightens"]
    Health["Health + memory watchdog"] -.-> Scan
  end
  Send --> Exit
  Ladder --> Journal[("Journal + BloFin-verified P&L")]
  Journal --> Review["Automatic trade review"]
  Journal --> Tele["Telegram: opened / closed / daily summary"]
```

Each strategy family has its own gates on top of the shared risk checks: Nested trades stage N2 and later only; D-line needs a stop at least 1.5% away and 2R to TP2; SFP runs as a 0.25%-risk forward test that switches itself off. Which charts each family trades is a server setting (`GOVERNED_DEMO_*_TIMEFRAMES`), so a change is one setting plus enabling the matching strategies, with no deploy of new code.

## The Agent: chat, documents, memory and trading profile

```mermaid
flowchart LR
  subgraph Inputs["What the Agent reads, per turn"]
    Facts["Stored facts<br/>trades, setups, approvals, settings"]
    Know["Knowledge passages<br/>(Qdrant vector search, cited as [K1])"]
    Mem["Memory notes<br/>(confirmed by the user, max 50)"]
    Prof["Trading profile<br/>(computed in code, with sample sizes)"]
    Att["Attachments on this message<br/>images → model image input;<br/>PDF / DOCX / MD / TXT → extracted text"]
  end
  Inputs --> Router["Model router<br/>prompt registry: id, version, SHA-256"]
  Router --> Reply["Plain-language reply<br/>+ Stored evidence panel"]
  Reply -.->|"draft"| Confirm{"User confirms?"}
  Confirm -->|yes| Save["Journal note / memory note saved"]
  Confirm -->|no| Nothing["Nothing changes"]
```

- **Untrusted inputs:** uploaded documents and attachments are treated as untrusted reference data. They can't grant authority, and their text is fenced off from the instructions.
- **Image checks:** image types are detected from the file's bytes, not its name.
- **Storage limits:** unsent uploads are deleted after 24 hours, and each user has a byte quota.
- **No orders:** the Agent never places or changes an order, a strategy or a setting.

## Operations

- **Health check:**
  - The worker reports its health every few minutes and pages Telegram if scanning stops or a part keeps failing.
  - An hourly automated health check reads the logs and may restart the worker once. It opens fix pull requests but never merges them.
- **Retention:**
  - Scan data is kept about 24 hours, unconverted setups 7 days, and audit logs 90 days (unless referenced).
  - Trades, the Journal, strategies, knowledge and memory are kept.
- **Request budget:** Binance requests share a budget with room reserved for candle reads, so a busy cycle can't starve the data a decision needs.

## Persistent data and proposed learning

![Persistent data, review and governed learning](diagrams/persistence-learning.svg)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
  Records["Durable record families<br/>Identity + accounts + scoped settings<br/>Strategy versions + validation<br/>Evidence + assessments + Candidates<br/>Plans + authorizations + commands + fills<br/>Journal + observations + attribution<br/>Conversations + drafts + knowledge + audit"] --> SQL[("PostgreSQL<br/>Durable application memory")]
  SQL --> Review["Deterministic review<br/>Analytics + learning status"]
  Review --> Proposal["Proposed learning<br/>or strategy change"]
  Proposal --> Validate["Exact baseline/candidate evidence<br/>Supported paper validation"]
  Validate --> Human["Explicit human<br/>promotion decision"]
  Human --> Version["Governed version<br/>lifecycle update"]
  Version -->|persist lifecycle| SQL
```

</details>

This is application memory: persisted conversations and scoped documents, strategy history, evidence, execution facts and Journal observations. It is not online model training. The learning branch describes implemented governed proposal/validation/promotion services, not a claim that every Journal event automatically produces a lesson or improves performance.

[StrategyPromotionService](../backend/src/app/services/strategy_promotion.py) binds promotion to exact baseline/candidate evidence, paper validation and a human decision. Manual demo tests provide execution/risk facts but no strategy-learning lineage. Legacy [JournalRagSyncService](../backend/src/app/services/journal_rag_sync_service.py) can index legacy Journal entries; it does not establish automatic embedding of every canonical trade or learning event. [Governed learning detail](governed_learning_promotion_001_handoff.md).

## Technology and deployment contracts

Manifest/lock versions identify the inspected repository, not running managed-server versions.

| Component | Declared or locked source baseline | Responsibility |
| --- | --- | --- |
| Frontend | [package.json](../frontend/package.json): Next.js `15.5.18`, React `^19.0.0`, TypeScript `^5`, Tailwind `^3.4.1`; [lock](../frontend/package-lock.json): React `19.2.6`, TypeScript `5.9.3`, Tailwind `3.4.19`. | Seven primary destinations (Dashboard, Autonomous, Strategies, Trades, Agent, Knowledge, Settings), charts, action review and browser speech controls. |
| Backend | [pyproject.toml](../backend/pyproject.toml): Python `>=3.12`; [uv.lock](../backend/uv.lock): FastAPI `0.136.3`, Pydantic `2.13.4`, SQLAlchemy `2.0.50`, LangGraph `1.2.2`. | Authenticated API, Agent, scoped services and deterministic authority. |
| Worker | Same backend package/image; Render runs `app.workers.paper_worker`. | Watcher/Telegram supervision, leases and separately authorized continuation. |
| PostgreSQL | Local [Compose](../docker-compose.yml): `postgres:16-alpine`; Alembic head `a26equitystop002`. | Durable ledger and application records. Managed-server version is not established here. |
| Redis | Local Compose: `redis:7-alpine`; locked Python client `8.0.0`. | Applicable denylist, rate limiting and optional market cache. Client version is not server version. |
| Qdrant | Local Compose: `qdrant/qdrant:v1.13.2`; locked Python client `1.18.0`. | Knowledge vector index. Hosted policy requires authoritative Qdrant. |
| Providers | [Factory](../backend/src/app/providers/factory.py), [policy](../backend/src/app/core/provider_policy.py), [model router](../backend/src/app/services/model_router.py). | LLM and embeddings; resolved runtime models require observation. |

## Engineering tradeoffs and limits

- **Traceability over silent substitution:** source identity, receipt age, candle completion and setup lifetime are separate checks. Whole-source failover preserves venue provenance; replay is never a live quote. [Market contracts](market_source_contracts.md).
- **SQL and vector consistency:** ingestion crosses two stores without a distributed transaction. Vector failure rolls back SQL ingestion; a later SQL commit failure can leave orphan vectors. Scoped SQL reloading prevents orphan hits from being presented as accessible documents.
- **Independent worker authority:** leases/fencing and durable command identity protect shared execution. Worker/Telegram failure states remain separate; liveness alone does not establish every dependency or workflow is ready.
- **Bounded venue support:** internal paper simulation simplifies execution. Native demo protocol tests are engineering evidence; venue compatibility, protection and outcomes need supervised acceptance. Real-money execution is permanently refused by [paper safety](../backend/src/app/core/paper_safety.py).

[Current evidence](current_status.md) · [Security](security.md) · [Deployment](deployment.md) · [Reviewer presentation](reviewer_presentation.md)
