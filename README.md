<p align="center"><img src="screenshots/00-banner.png" alt="AlphaTrade AI: your trading, with a system" width="100%"></p>

<p align="center">
<img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
<img alt="Next.js" src="https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white">
<img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white">
<img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white">
<img alt="Redis" src="https://img.shields.io/badge/Redis-DC382D?logo=redis&logoColor=white">
<img alt="Qdrant" src="https://img.shields.io/badge/Qdrant-vector%20search-DC244C">
<img alt="LLM engineering" src="https://img.shields.io/badge/LLM-agent%20%7C%20RAG%20%7C%20evals%20%7C%20guardrails-8B5CF6">
<img alt="Docker" src="https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white">
<img alt="GitHub Actions" src="https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white">
</p>

<p align="center"><b>An AI trading copilot I designed, built and run end to end.<br>A production-style LLM system: a grounded agent, RAG, evals, guardrails and an autonomous bot, all behind strict safety gates.</b></p>

<p align="center"><a href="https://alphatrade.sofienfejji.com/login"><b>👉 Try the live demo</b></a> &nbsp;·&nbsp; click <b>Try the demo</b> on the sign-in page. No account needed.</p>

> [!NOTE]
> This is the **public showcase** of AlphaTrade AI. The source code is private. **Code access is available on request** for interviews and technical reviews: reach out on LinkedIn.

---

## What it is

I used to trade on gut feeling. AlphaTrade AI replaces that with a system: an autonomous bot trades my rule-based strategies on a **demo account**, my own real trades are mirrored **read-only** into the same journal, and an AI agent answers from my playbook and trade history. I follow and steer everything from Telegram.

This page is about **how it is engineered**: the architecture, the AI layer, the way it is tested and reviewed, and how it runs.

![Dashboard: performance KPIs, P&L calendar, performance score and equity curve](screenshots/01-dashboard.png)
<sub>Screenshots show synthetic sample data, not a real account.</sub>

| | What to look at |
| --- | --- |
| 🧠 **AI engineering** | A grounded agent with no tool access, RAG with verified citations, a tiered model router, versioned prompts, guardrails and evals that gate CI |
| 🤝 **Engineering workflow** | Several AI coding agents work in parallel under written rules, with an adversarial review on every change and human merge decisions |
| 🛡️ **Safety** | Real-money trading is refused in five independent layers. The AI can only draft; a human confirms |
| ⚙️ **Operations** | Separate API and trading worker, health monitoring with paging, structured logs, metrics and runbooks |

## Architecture

```mermaid
flowchart LR
  subgraph Client["Client"]
    U(["Web + mobile browser"])
    TG(["Telegram"])
  end
  subgraph App["AlphaTrade AI"]
    WEB["Web app<br/>Next.js · Vercel"]
    API["API<br/>FastAPI · Render"]
    AG["AI agent<br/>model router · RAG · memory · guardrails"]
    BOT["Trading worker<br/>scanner · risk checks · orders · exits"]
  end
  subgraph Data["Data"]
    PG[("PostgreSQL<br/>ledger · journal · strategies · audit")]
    VDB[("Qdrant<br/>knowledge vectors")]
    RD[("Redis<br/>rate limits · token denylist · cache")]
  end
  subgraph External["External"]
    LLM["LLM + embedding providers"]
    MD["Market data<br/>primary + backup source"]
    EX["Exchange demo account<br/>bot orders"]
    LV["Exchange real account<br/>read-only"]
  end
  U --> WEB --> API
  API --> AG
  AG --> LLM
  AG --> VDB
  API --> PG
  API --> RD
  BOT --> PG
  BOT --> MD
  BOT --> EX
  BOT -->|read-only| LV
  BOT <--> TG
  BOT -.->|co-pilot questions| AG
```

- **Two processes, one image.** The API and the trading worker are deployed separately from the same Docker image. They never call each other: they coordinate through PostgreSQL records, leases and fencing, so only one worker can trade at a time and a restart cannot double-send an order.
- **A supervised worker.** The worker runs each job (market scanner, exit manager, Telegram, account sync) in its own thread with its own health record and failure counter. A memory watchdog exits cleanly before the host kills the process.
- **Deterministic core, AI at the edge.** Strategy detection, risk checks and order placement are plain, tested code. The language model explains, summarises and drafts. It never decides a trade.
- **Everything is traceable.** Each trade links market data → setup → plan → risk decision → order → fills → review. Trade history is append-only, enforced in the database.

More diagrams and detail: [docs/architecture.md](docs/architecture.md) · [system architecture](screenshots/06-system-architecture.png) · [trade workflow](screenshots/07-trade-workflow.png) · [agent answer flow](screenshots/08-agent-grounding.png)

## Tech stack

| Layer | Technology |
| --- | --- |
| Web app | Next.js 15, React 19, TypeScript, Tailwind CSS, TanStack Query, Recharts, Lightweight Charts · installable as a PWA |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, LangGraph, structlog |
| Data | PostgreSQL (system of record), Redis (rate limits, token denylist, cache), Qdrant (vector search) |
| AI | Tiered LLMs and embeddings behind a model router · RAG · vision (chart screenshots, PDFs) · long-term memory |
| Integrations | Two market-data sources with automatic failover · exchange API (demo trading, read-only real account) · Telegram Bot API |
| Quality | Pytest, Ruff, mypy (strict on safety modules), ESLint, Vitest, Playwright |
| Infrastructure | Docker, Render (API + worker), Vercel (web), GitHub Actions, Prometheus-format metrics |

## AI engineering

### A grounded agent that cannot act

```mermaid
flowchart LR
  Q(["Question<br/>+ optional chart or PDF"]) --> G1["Input guardrails<br/>injection · moderation"]
  G1 --> R["Intent routing<br/>deterministic code"]
  R --> F["Facts read by code<br/>trades · strategies · settings"]
  R --> K["Retrieval<br/>playbook · notes · documents"]
  R --> M["Memory + trading profile"]
  F --> MR["Model router<br/>tier · fallback · prompt id + version + SHA-256"]
  K --> MR
  M --> MR
  MR --> G2["Output guardrails<br/>policy · citations · redaction"]
  G2 --> A(["Answer + evidence panel"])
  A -.->|proposed change| D{"I confirm?"}
  D -->|yes| S["Validated again, then saved"]
  D -->|no| N["Nothing changes"]
```

- **No tools for the model.** Code decides what to read and hands the model a bounded set of facts. The model writes the answer. It cannot call an API, place an order or change a setting.
- **Drafts, not actions.** Anything that would change data (a journal note, a memory note, a strategy edit) is a typed draft. Confirming it is a separate request that re-checks ownership, the exact content hash and the current state.
- **Honest about missing data.** If a fact is not in the records, the answer says so instead of guessing. Each reply ships with an evidence panel showing what it was built from.
- **Memory with consent.** The agent proposes notes about how I trade; only notes I confirm are kept and read in later conversations. A trading profile is computed in code from my ratings and real trades, with sample sizes shown.

### RAG

- My playbook, rules, notes and uploaded documents are chunked, embedded and indexed in Qdrant, with PostgreSQL as the source of truth.
- Retrieval is **scoped per user**. Every hit is reloaded from PostgreSQL before it can be shown, so a stale or orphaned vector can never leak a document.
- A relevance floor returns **nothing** rather than a weak match, and **cited passages are verified** against the retrieved set, so the model cannot cite a source it was not given.
- Retrieved text and uploads are treated as **untrusted data**: scanned for injection, fenced off from the instructions, and never able to grant authority.

### Model router

- Each call declares a **purpose** (intent classification, narrative, lesson synthesis, general answer…). The router maps it to a **tier**: a stronger model for reasoning, a cheaper one for routine work.
- A third tier is **never sent to a model**: risk, kill switch, permissions and execution decisions stay deterministic by design.
- Timeouts fall back to the lower tier or to a facts-only reply, and the fallback is counted in metrics. In hosted environments a missing provider **fails closed** instead of silently using a mock.
- Every call records telemetry: purpose, tier, model, estimated cost, fallback, and the prompt's fingerprint.

### Prompt provenance

Every system prompt lives in a versioned file with an id and a version number. At call time the registry records the id, the version and the **SHA-256 of the exact text sent**, so any answer can be traced back to the instructions that produced it, and a silent prompt edit is impossible.

### Guardrails

| Stage | What runs |
| --- | --- |
| Input | Prompt-injection detection and moderation |
| Context | Retrieved snippets re-scanned and quoted as untrusted before they reach the model |
| Output | Policy checks (no guarantees, no "all-in" language, no claim that a real order was placed, mock or stale data must be disclosed), citation verification, structured-output validation |
| Fallback | An answer that fails validation is replaced by a deterministic, facts-only reply |
| Logs | Secrets and tokens are redacted before anything is logged |

### Evals in CI

Three offline eval suites run as a CI job, and a failing threshold fails the build:

| Suite | What it checks |
| --- | --- |
| **Agent** | Answer behaviour: risk context included, approval status stated, unsafe model output replaced by the safe fallback |
| **RAG retrieval** | The real ingest → index → search pipeline on a corpus with deliberate look-alike documents. Gates: **recall@3 ≥ 0.80**, **MRR ≥ 0.70**, and 100% correct "no relevant source" answers |
| **Guardrails** | Cases that must be rejected (guarantees, order instructions, hidden stale data) and cases that must pass |

These suites are small and deterministic on purpose: they are regression gates that run without paid model calls. They do not claim to measure overall model quality.

### AI beyond the chat

- **Telegram co-pilot.** A second interface to the same system. Messages go through a **strict grammar first**; the language model is used only to understand free-form questions. Answers are read-only queries on my data, and anything that changes the bot comes with an Undo.
- **Automatic reviews.** Every closed trade gets a review, with weekly and monthly summaries of what went wrong and why.
- **A nightly research agent** proposes rule changes and scores them in a sandbox ([Research approach](#research-approach)).

## Engineering workflow

I build this with several AI coding agents (Claude Code, Cursor, Codex) working in parallel. I own the product, the architecture and every merge decision. What keeps that safe is process, written down in the repository and enforced by CI:

```mermaid
flowchart LR
  I["Issue<br/>claimed by one agent"] --> P["Plan<br/>draft PR, approved before code"]
  P --> B["Agent branch<br/>one concern per PR"]
  B --> T["Focused tests<br/>while iterating"]
  T --> F["Full gate<br/>on the final commit"]
  F --> G{"Adversarial review<br/>verdict on the exact commit"}
  G -->|conditions| B
  G -->|go| C["CI gates"]
  C --> M["My merge decision"]
```

- **Written rules for agents.** One instruction file for all agents: branch prefixes per agent, one agent per issue, one concern per pull request, no history rewrites, no pushing to `main`.
- **Plan before code.** Any significant task starts as a plan document in a draft pull request. No code until it is reviewed and I approve.
- **Adversarial review on every change.** A separate reviewer agent's job is to find what is wrong. Its verdict is tied to the exact commit: a new push means a new review, and open conditions block the merge.
- **Single-owner hot files.** Database migrations, the exchange client, risk limits, CI and lockfiles change in one pull request at a time, with code owners.
- **Human approval gates.** Production deploys, shared-database migrations, credentials, spending and anything near live trading need my explicit OK in my own words. Another agent's say-so never counts.
- **Decisions on record.** Architecture decision records, dated plans, and independent code and security audits. The latest security audit (1 Dec 2026) found no critical or high issues.

### CI gates

| Job | What it enforces |
| --- | --- |
| **Backend** | Ruff lint and format, then tests selected from the changed files. Any schema change pulls in every migration test |
| **Full backend** | mypy strict on the safety modules, the complete suite against PostgreSQL, and a guard that fails the run if tests were silently skipped |
| **Deployment safety** | Config and deploy-script tests, plus self-checks of the smoke-test and activation scripts |
| **Frontend** | ESLint, TypeScript, Vitest, a production build, and a check that the generated API client matches the backend's OpenAPI contract |
| **AI evals** | The agent, RAG and guardrail suites above |
| **Docker build** | The backend image builds |
| **End-to-end** | Playwright smoke tests in a real browser |

Together that is **10,000+ automated tests**. A migration guard fails CI if a schema change would drop or rewrite data without a written justification.

## Security and safety

**Trading safety**

- **The bot cannot trade real money.** That is refused in five independent layers: at settings load (the process will not start), in the settings object, at credential release, in the exchange client, and before every single order. One misconfiguration cannot open a live path.
- **The real account is read-only by construction.** A separate client can only send allowlisted read requests, and each cycle first asks the exchange what the key may do. A key that can trade or withdraw stops the cycle.
- **Layered limits.** Per-trade checks, a daily account stop that arms a kill switch, and one position per market. A blocked trade is final: no later step can override it.
- **Fail closed.** Stale or gapped market data, a clock that disagrees with the database, or an uncertain order state all lead to "skip and record", never to a guess.

**Application security**

- Sign-in with two-factor authentication, role-based access and tenant-scoped data access.
- Token denylist and rate limiting in Redis, per-user upload quotas, file types detected from bytes rather than names.
- Secrets only from the environment, never in code, logs or pull requests; logs are redacted.
- Each demo visitor gets an **isolated sandbox** with synthetic data that is removed automatically after 24 hours. My real data is never shown.

## Reliability and observability

- **Health endpoints** for liveness, dependency readiness and the worker's heartbeat. A stale heartbeat pages me on Telegram, once per gap, not in a loop.
- **Structured JSON logs** with request and trace ids bound in middleware.
- **Prometheus-format metrics** for request rate, errors and duration, with low-cardinality labels, behind a scrape token.
- **Model-call telemetry**: every LLM call is recorded with its purpose, model, estimated cost and prompt fingerprint, with a daily spend warning.
- **Audit events** for security and workflow actions, queryable through the API.
- **Market-data failover**: if the primary source blocks requests, the worker switches to the backup source on its own and shows which one it is reading. Requests share a budget so a busy cycle cannot starve the data a decision needs.
- **Data retention** jobs keep scan data short-lived and keep trades, the journal and audit history.

## Infrastructure and deployment

| | |
| --- | --- |
| **Hosting** | API and worker as two Docker services on Render, defined in a blueprint file. Web app on Vercel. Custom domain |
| **Database changes** | Alembic migrations run as a pre-deploy step, so a failed migration stops the release before new code starts |
| **Configuration** | Safety-critical settings are pinned in the blueprint and can only change through a reviewed pull request. Operator flags live in the dashboard and survive redeploys |
| **Feature switches** | Every risky capability ships default-off behind its own flag and is armed step by step |
| **Runbooks** | Deploy, rollback, backup and restore runbooks, with a recorded restore drill and post-deploy smoke scripts |
| **Config, not deploys** | Strategies, markets and timeframes change in the app, with no code change and no redeploy |

## Product tour

| | |
| --- | --- |
| ![Trades: every bot and hand trade with strategy, prices, fees and P&L](screenshots/02-trades.png) | ![Stats by strategy, market and source](screenshots/03-stats-by-strategy.png) |
| **Journal:** every trade recorded automatically, bot and real account kept apart | **Analytics:** by strategy, market, timeframe and source |
| ![Agent memory: my rules and preferences](screenshots/04-agent-memory.png) | ![Telegram alerts with per-message switches](screenshots/05-telegram-alerts.png) |
| **Agent memory:** notes I confirmed, read in every conversation | **Telegram:** real-time updates, each one switchable |

The [live demo](https://alphatrade.sofienfejji.com/login) gives each visitor a private sandbox with sample data. The AI agent chat is switched off there for security and cost reasons, and the research lab is view-only.

## Research approach

Strategy changes are treated like machine-learning experiments, so I cannot fool myself:

- **Real code, real costs.** Backtests replay the bot's own strategy code with fees and slippage, on **44,000+ historical setups** across three years of market data ([report](docs/strategies/backtest_report_2026-11-26.md)).
- **Written down first.** Each idea and its pass rule are fixed before any result exists.
- **Recent data to develop, older data as the final exam.** Ideas are tested on the two most recent years, the market the bot actually trades in. A separate, older period is kept locked. An idea only gets to see it after it passes, and only once, so a lucky fit cannot slip through.
- **A nightly research agent.** Each night an AI agent proposes small rule changes and a fixed harness scores them. The agent works offline, with no keys, and cannot edit the harness, the data or the pass rule. Every run is logged with a fingerprint of the exact rules and data, pass or fail.
- **Nothing reaches the bot without my approval.** So far no idea has cleared the bar, so the bot's rules are unchanged. That is the process working.

## Limits and what's next

- The bot trades a **demo account only**. It is net positive so far, but the sample is small and does not prove an edge.
- The evals are regression gates on small, fixed datasets. Broader quality measurement on real conversations is the next step for the AI layer.
- Next: better entry rules through the research loop, Telegram trade instructions on the demo account (built, being switched on step by step), and more demo evidence before any real-money decision.

More in [limitations and roadmap](docs/limitations_roadmap.md).

## Read more

- [Architecture](docs/architecture.md)
- [Limitations and roadmap](docs/limitations_roadmap.md)
- Strategy research: [3-year backtest report](docs/strategies/backtest_report_2026-11-26.md) ([PDF](docs/strategies/backtest_report_2026-11-26.pdf)) · [strategy rules](docs/strategies/strategy_spec_v1.md) ([PDF](docs/strategies/strategy_spec_v1.pdf)) · [SFP research](docs/strategies/sfp_research_round3.md)

---

<sub>The bot trades a demo account. Not financial advice. © 2026 Sofien Fejji. All rights reserved. See <a href="LICENSE">LICENSE</a>.</sub>
