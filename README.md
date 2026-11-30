# AlphaTrade AI

**An AI trading copilot, built from scratch: a bot that trades my own strategies, an AI agent that knows my rules, and a journal that measures everything.**

> [!NOTE]
> This is the **public showcase** of AlphaTrade AI: product, architecture, research and screenshots. The source code is in a private repository; **code access is available on request** for interviews and reviews.

![Dashboard: performance KPIs, P&L calendar, performance score and equity curve](screenshots/01-dashboard.png)
<sub>Screenshots use synthetic sample data, not a real account.</sub>

## Why I built it

I used to trade crypto on gut feeling. Early wins, then the market took it all back. The problem wasn't the setups. It was the missing system. AlphaTrade is that system: every trade has a reason, a plan, a stop and a review, and the strategies are tested before they ever touch the bot.

## Highlights

- **Hands-free scanning.** The bot scans five crypto assets around the clock across three timeframes, and acts only when every rule passes.
- **My strategies, changed in the app.** Strategies, timeframes, coins and risk can be changed in the app at any time, with no code and no redeploy.
- **An AI agent that knows my rules:**
  - Chat, chart screenshots, PDFs and voice.
  - It answers from my own playbook, journal and trading history, with sources.
  - It remembers my preferences and calls me out when I'm about to break my own rules.
- **Research before rules.** Every strategy change is replayed on three years of market data and judged on a blind year it was never tuned on.
- **Automatic journaling.** Every trade is logged with entry, exit, fees and R-multiple, plus an automatic review. Stats per strategy, asset and source.
- **Telegram on my phone.** A message for every trade opened and closed, a daily summary and a monthly review. SFP setups get one-tap Take/Skip ratings, which teach the app how good my own judgment is.
- **Risk first:**
  - 1% risk per trade, a daily loss stop and an account kill switch.
  - A backup stop on the exchange.
  - Real money switched off by design.

## Screenshots

| | |
| --- | --- |
| ![Trades: every bot and hand trade with strategy, prices, fees and P&L](screenshots/02-trades.png) | ![Stats by strategy, coin and source](screenshots/03-stats-by-strategy.png) |
| **Trades:** every trade journaled automatically | **Stats:** by strategy, coin, timeframe and source |
| ![Agent memory: rules and preferences the agent reads in every conversation](screenshots/04-agent-memory.png) | ![Telegram alerts with per-message switches](screenshots/05-telegram-alerts.png) |
| **Agent memory:** my rules, read in every conversation | **Telegram alerts:** with on/off switches; safety alerts always on |

## What the demo bot trades

> [!NOTE]
> Snapshot of the staging configuration on 30 November 2026. Settings change as strategies are refined; current status is the dated record.

| Strategy | Idea | Charts | Risk per trade | Exits |
| --- | --- | --- | --- | --- |
| **Nested Continuation** | Join a trend on its 2nd or later continuation (stage N2+) | 30m and 1h on all coins; 15m on ETH, ZEC, TAO | 1% | Stepped: 15% at 0.75R, 50% at the next level, 20% at the one after, 15% trailed |
| **D-line** | Trade a trendline break in the direction of the 4h trend | 1h | 1% | Same stepped ladder; stop beyond the structure, at least 1.5% away |
| **SFP** (forward test) | Fade a sweep of a swing high or low | 1h | 0.25% | One target; the test switches itself off at −8R or if negative after 50 trades |

Coins: BTC, ETH, ZEC, TAO, HYPE, long and short. The scanner re-checks every strategy about once a minute and confirms setups only on closed candles. Open trades are watched every few seconds, with a backup stop resting on BloFin.

**Account guards:**

- 5% daily loss stop: no new trades for the rest of the day.
- 10% equity drop from the 00:00 UTC baseline arms the kill switch; only a human can clear it.
- Isolated margin at 10x.
- One position per coin.

## How a trade happens

```mermaid
sequenceDiagram
  autonumber
  participant M as Binance USD-M<br/>(public candles + trades)
  participant W as Watcher<br/>(paper worker)
  participant R as Risk + eligibility
  participant B as BloFin demo
  participant J as Journal
  participant T as Telegram
  M->>W: candle closes (15m / 30m / 1h)
  W->>W: run approved strategy rules on closed candles
  W->>R: confirmed setup → immutable plan (entry, size, stop, targets)
  R->>R: kill switch, daily stop, stage / stop-distance rules, fees vs risk
  R->>M: fresh price read (≤ 10 s old)
  R->>B: market entry + backup stop (reduce-only)
  B-->>W: fills read back and verified
  W->>T: "Trade opened" (coin, side, size, risk, R:R)
  loop every few seconds
    W->>B: manage stop and take-profit steps
  end
  B-->>J: closing fills, fees and P&L from BloFin
  W->>T: "Trade closed" ($ P&L, R)
  J->>J: automatic trade review (won / no follow-through / level broke…)
```

If any check fails, the bot records the reason ("why not traded") instead of trading. A refusal is never retried with looser rules.

## The AI agent

```mermaid
flowchart LR
  You(["You"]) --> Chat["Chat<br/>text, screenshots, PDFs"]
  Chat --> Agent{{"Agent<br/>(LLM behind a model router)"}}
  Docs["Documents<br/>playbook, risk rules, your thoughts<br/>(chunked + vector search)"] --> Agent
  Mem["Memory<br/>your confirmed notes and rules"] --> Agent
  Prof["Trading profile<br/>computed from your Take/Skip calls,<br/>hand trades and bot reviews"] --> Agent
  Records[("Recorded trades,<br/>setups, settings")] --> Agent
  Agent --> Answer["Answer with citations [K1]<br/>+ sample sizes, never invented numbers"]
  Agent -.->|"drafts only, needs your Confirm"| Actions["Journal note / memory note"]
```

- **Chat:** discuss a trade, attach a chart or a PDF, ask why a setup was skipped.
- **Documents:** reference material the agent searches and cites.
- **Memory:** short rules about you, read in every conversation.
- **Trading profile:** read-only statistics on your own decisions.
- **No orders:** the agent can't place or change an order, a strategy or a setting.
- **Prompt provenance:** every model call records the SHA-256 of its system prompt.

## Built like a production product

| | |
| --- | --- |
| **Scale** | 1,390+ commits · 450+ merged pull requests |
| **Quality** | about 7,700 automated tests (backend and frontend) · evaluation suites for the AI agent, retrieval (RAG) and guardrails · every change reviewed before it ships |
| **Architecture** | FastAPI API and a separate trading worker sharing PostgreSQL; leases and fencing so only one worker trades; layered safety checks so a real-money order path cannot be reached |
| **Security** | two-factor sign-in · organization-scoped data that fails closed · secrets only in environment variables |
| **AI** | model router · prompt registry with versioned prompts · retrieval over my own documents · image and document input · per-user memory |
| **Operations** | health checks and Telegram paging when scanning stops · automatic data retention · request budgets for market data |

## Tech stack

| Layer | Technology |
| --- | --- |
| Web app | Next.js, React, TypeScript, Tailwind CSS, Recharts (Vercel) |
| API and worker | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 and Alembic, LangGraph (Render) |
| Data | PostgreSQL, Redis, Qdrant (vector search) |
| AI | OpenAI-compatible LLM and embeddings behind a model router |
| Integrations | Binance and Bybit market data, BloFin demo exchange, Telegram |
| Quality | Pytest, Ruff, mypy, ESLint, Vitest, Playwright |

## Read more

- [Architecture](docs/architecture.md): system, trading loop, safety layers, the AI agent and operations, with diagrams.
- [3-year backtest](docs/strategies/backtest_report_2026-11-26.md) ([PDF](docs/strategies/backtest_report_2026-11-26.pdf)): how strategies are chosen, judged on a blind year.
- [Strategy spec](docs/strategies/strategy_spec_v1.md) ([PDF](docs/strategies/strategy_spec_v1.pdf)): the rules in plain words.
- [SFP research](docs/strategies/sfp_research_round3.md): 570 settings tested and none passed. Honest research.
- [Limitations and roadmap](docs/limitations_roadmap.md).
- Diagrams: [system](screenshots/06-system-architecture.png) · [trade workflow](screenshots/07-trade-workflow.png) · [agent grounding](screenshots/08-agent-grounding.png).

## Code access

The source code is private. For an interview or a technical review, I can grant temporary read access to the full repository, with its history, tests and CI. Contact me on LinkedIn.

---

Runs on a demo account. Not financial advice. © 2026 Sofien Fejji. All rights reserved. See [LICENSE](LICENSE).
