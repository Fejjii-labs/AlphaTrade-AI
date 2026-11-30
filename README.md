<p align="center"><img src="screenshots/00-banner.png" alt="AlphaTrade AI: your trading, with a system" width="100%"></p>

<p align="center">
<img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white">
<img alt="Next.js" src="https://img.shields.io/badge/Next.js-frontend-000000?logo=nextdotjs&logoColor=white">
<img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-data-4169E1?logo=postgresql&logoColor=white">
<img alt="RAG" src="https://img.shields.io/badge/AI-agent%20%2B%20RAG-8B5CF6">
<img alt="Tests" src="https://img.shields.io/badge/tests-~7%2C700-22C55E">
<img alt="Pull requests" src="https://img.shields.io/badge/merged%20PRs-450%2B-0EA5E9">
</p>

<p align="center"><b>A bot that trades my own crypto strategies around the clock, an AI agent that knows my rules,<br>and a journal that measures every trade. Designed, built, tested and run end to end.</b></p>

> [!NOTE]
> This is the **public showcase** of AlphaTrade AI. The source code lives in a private repository; **code access is available on request** for interviews and technical reviews.

---

## The problem

I used to trade crypto on gut feeling. Early wins, a lot of confidence, and then the market took it all back. The setups weren't the problem. The problem was **no system**: no rules I actually followed, no journal, no way to know what really worked, and hours spent staring at charts.

## The solution

**AlphaTrade AI** turns trading into a process: every trade has a reason, a plan, a stop and a review, every strategy is tested before it trades, and an AI agent keeps me honest.

![Dashboard: performance KPIs, P&L calendar, performance score and equity curve](screenshots/01-dashboard.png)
<sub>Screenshots show synthetic sample data, not a real account.</sub>

## What it does

| | |
| --- | --- |
| ⏱️ **No more screen-watching** | The bot scans **five crypto assets, 24/7, on three timeframes**, about once a minute, and only acts when every rule passes. |
| 🔧 **My strategies, my way** | Strategies, timeframes, coins and risk are changed **inside the app, any time**, with no code and no redeploy. |
| 🧠 **An AI agent that knows me** | I chat with it, send it **chart screenshots or PDFs**, or **talk to it by voice**. It answers from **my own playbook, journal and trading history**, cites its sources, remembers my rules, and calls me out when I'm about to break one. |
| 📈 **A trading profile that learns** | It compares the setups I'd take with the ones I'd skip, and tells me which of my instincts actually make money. |
| 🔬 **Research before rules** | Every strategy is replayed on **three years of market data** and judged on a **blind year** it was never tuned on, before it reaches the bot. |
| 📓 **Automatic journal** | Every trade is logged with entry, exit, fees and R-multiple, plus an automatic review: *won*, *no follow-through* or *level broke*. |
| 📊 **One dashboard** | Equity curve, P&L calendar, win rate, profit factor, a performance score, and stats per strategy, coin and source. |
| 📲 **Telegram on my phone** | A message for every trade opened and closed, a daily summary and a monthly review with lessons. SFP setups get **one-tap Take / Skip** ratings. |
| 🛡️ **Risk first** | **1% risk per trade**, a daily loss stop, an account kill switch and a backup stop on the exchange. Real money is switched off until the data proves the strategies. |

## Results so far

- **Profitable so far:** the strategies running on the bot are in profit so far on the demo account.
- **Built to evolve:** markets change, so the strategies keep changing too. Every change goes through the same loop: research → backtest on a blind year → demo → review.
- **Honest research:** one popular setup was tested in **570 settings** and none of them passed, so it never got real risk. Saying "no" early is a feature.

## A closer look

| | |
| --- | --- |
| ![Trades: every bot and hand trade with strategy, prices, fees and P&L](screenshots/02-trades.png) | ![Stats by strategy, coin and source](screenshots/03-stats-by-strategy.png) |
| **Trades:** every trade journaled automatically | **Stats:** by strategy, coin, timeframe and source |
| ![Agent memory: my rules and preferences, read in every conversation](screenshots/04-agent-memory.png) | ![Telegram alerts with per-message switches](screenshots/05-telegram-alerts.png) |
| **Agent memory:** my rules, in every conversation | **Telegram alerts:** each message switchable; safety alerts always on |

<!-- Add real screenshots here: 06-agent-chart-answer.png (agent answering a chart), 07-bot-page.png (scanner + strategy grid), 08-telegram-phone.png (trade opened / closed on the phone). -->

## How it works

```mermaid
flowchart LR
  A["📡 Live market data<br/>5 crypto assets"] --> B["🔍 Scanner<br/>my strategies, every minute"]
  B --> C{"✅ Every rule<br/>and risk check passes?"}
  C -->|no| D["📝 Skip, and record why"]
  C -->|yes| E["⚡ Order on the exchange<br/>stop placed first"]
  E --> F["🎯 Take profits in steps<br/>trail the rest"]
  F --> G["📓 Journal + automatic review"]
  G --> H["📊 Dashboard & stats"]
  G --> I["📲 Telegram"]
  G --> J["🧠 AI agent & trading profile"]
```

**The AI agent** reads, for every question:
- **My documents:** playbook, risk rules, notes, with vector search and citations.
- **My memory notes:** my rules and preferences.
- **My trading profile and recorded trades.**
- **Whatever I attach:** a chart screenshot or a PDF.

It **cannot place or change an order, a strategy or a setting**. It advises; the rules decide.

## Built like a production product

| | |
| --- | --- |
| **Scale** | 1,390+ commits · **450+ merged pull requests** |
| **Quality** | **~7,700 automated tests** (backend and frontend) · evaluation suites for the AI agent, retrieval and guardrails · every change reviewed before it ships |
| **Architecture** | Web app, API and an independent trading worker sharing one database; only one worker can trade at a time; layered safety checks before any order |
| **Security** | Two-factor sign-in · every record scoped to its owner · secrets only in environment variables |
| **AI** | Model router · versioned prompts · retrieval over my own documents · image, document and voice input · per-user memory |
| **Operations** | 24/7 health monitoring with Telegram paging · automatic data retention · rate-limit budgets for market data |

## Tech stack

| Layer | Technology |
| --- | --- |
| Web app | Next.js, React, TypeScript, Tailwind CSS, Recharts, deployed on Vercel |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic, LangGraph, deployed on Render |
| Data | PostgreSQL, Redis, Qdrant (vector search) |
| AI | LLM and embeddings behind a model router; RAG; vision and voice |
| Integrations | Binance and Bybit market data, BloFin exchange (demo), Telegram |
| Quality | Pytest, Ruff, mypy, ESLint, Vitest, Playwright |

## What's next

- A **4h-trend filter** for the fastest strategy, already backtested on three years of data.
- Refining entries and stops from my own hand-marked chart examples.
- **Real-money readiness**, only after each strategy has enough demo trades (about 100) to confirm its backtest.

## Read more

- [Architecture](docs/architecture.md): how the system fits together, with diagrams.
- [3-year backtest report](docs/strategies/backtest_report_2026-11-26.md) ([PDF](docs/strategies/backtest_report_2026-11-26.pdf)): how strategies are chosen.
- [Strategy rules](docs/strategies/strategy_spec_v1.md) ([PDF](docs/strategies/strategy_spec_v1.pdf)): in plain words.
- [SFP research](docs/strategies/sfp_research_round3.md): why one strategy was turned down.
- [Limitations and roadmap](docs/limitations_roadmap.md).

## Code access

The source code is private. For an interview or a technical review, I'm happy to grant temporary read access to the full repository, including its history, tests and CI. Reach out on LinkedIn.

---

<sub>Runs on a demo account. Not financial advice. © 2026 Sofien Fejji. All rights reserved. See <a href="LICENSE">LICENSE</a>.</sub>
