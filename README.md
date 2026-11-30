<p align="center"><img src="screenshots/00-banner.png" alt="AlphaTrade AI: your trading, with a system" width="100%"></p>

<p align="center">
<img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
<img alt="Next.js" src="https://img.shields.io/badge/Next.js-000000?logo=nextdotjs&logoColor=white">
<img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white">
<img alt="AI agent" src="https://img.shields.io/badge/AI%20agent-RAG%20%7C%20vision%20%7C%20voice-8B5CF6">
<img alt="Telegram" src="https://img.shields.io/badge/Telegram-real--time%20alerts-26A5E4?logo=telegram&logoColor=white">
</p>

<p align="center"><b>A bot that trades my own crypto strategies around the clock, an AI agent that knows my rules,<br>and one dashboard that journals and measures every trade. Designed, built and run end to end.</b></p>

> [!NOTE]
> This is the **public showcase** of AlphaTrade AI. The source code is private; **code access is available on request** for interviews and technical reviews.

---

## From gut feeling to a system

I used to trade crypto on gut feeling. Early wins, a lot of confidence, and then the market took it all back. The setups weren't the problem. The problem was **no system**: no rules I actually followed, no journal, no way to know what really worked, and hours spent staring at charts.

**AlphaTrade AI is that system.** Every trade has a reason, a plan, a stop and a review. Every strategy is tested before it trades. An AI agent keeps me honest.

![Dashboard: performance KPIs, P&L calendar, performance score and equity curve](screenshots/01-dashboard.png)
<sub>Screenshots show synthetic sample data, not a real account.</sub>

## What it changed

| | Before | With AlphaTrade AI |
| --- | --- | --- |
| ⏱️ **Screen time** | Hours a day watching charts | **Zero.** The bot watches 5 crypto assets **24/7** and checks every setup **about every 60 seconds** |
| 📲 **Staying informed** | Checking charts and the exchange app | **Real-time Telegram messages** when a trade opens or closes, a daily summary and a monthly review |
| 🧭 **Discipline** | Rules bent in the moment | **Every rule checked on every trade.** A setup that fails a check is skipped, with the reason recorded |
| 🛡️ **Risk** | Position size by feel | **1% max risk per trade**, the stop placed with the entry, a daily loss stop and an account kill switch |
| 📓 **Journaling** | Rarely, and only the good trades | **100% of trades journaled automatically**, with entry, exit, fees, R-multiple and an automatic review |
| 🧠 **Learning from mistakes** | Same mistakes, again | An **AI agent** that reads my journal, rules and notes, **remembers my lessons**, and calls me out before I repeat one |
| 🔬 **Strategy decisions** | Based on the last few trades | Based on **44,000+ historical setups** over **3 years**, judged on a **blind year** the tuning never saw |
| 📊 **Knowing where I stand** | Guesswork | **One dashboard:** equity curve, P&L calendar, win rate, profit factor, a performance score, and stats per strategy and coin |

**Results so far:** the strategies running on the bot are **profitable so far** on the demo account. Markets change, so the strategies keep evolving, and **I refine them inside the app** with no code and no redeploy.

## Features

**🤖 Automated trading bot**
- Scans **5 crypto assets on 3 timeframes, 24/7**, and confirms setups on closed candles.
- Places the order with its **stop at entry**, takes profit in **steps** and **trails** the rest.
- Strategies, timeframes, coins and risk can be changed **in the app at any time**.

**🧠 AI trading agent**
- Chat, **chart screenshots**, PDFs and **voice conversation**.
- Answers from **my own playbook, risk rules, notes and trade history**, with citations (RAG).
- **Memory** of my rules and preferences, read in every conversation.
- A **trading profile** that compares the setups I'd take with the ones I'd skip, and shows which instincts make money.

**📓 Journal & analytics**
- Every bot and hand trade is journaled, with an **automatic post-trade review**.
- Dashboard KPIs, a **P&L calendar**, an **equity curve** and a **performance score**.
- Stats by **strategy, coin, timeframe and source**.

**🔬 Research & backtesting**
- The bot's own strategy code is replayed on **3 years of market data**, with fees and one position per coin.
- Settings are chosen on two years and judged once on a **blind year**.
- A losing idea is caught early: one popular setup was tested in **14,500+ settings**, and none passed.

**📲 Real-time Telegram**
- Trade opened and closed, a daily summary and a **monthly review with lessons**.
- **One-tap Take / Skip** ratings on setups, which train the trading profile.
- Each message can be switched on or off; safety alerts are always on.

**🛡️ Risk management**
- 1% risk per trade, a **daily loss stop**, an **account kill switch** and a **backup stop** on the exchange.
- **Real money stays off by design** until the data proves a strategy.

## A closer look

| | |
| --- | --- |
| ![Trades: every bot and hand trade with strategy, prices, fees and P&L](screenshots/02-trades.png) | ![Stats by strategy, coin and source](screenshots/03-stats-by-strategy.png) |
| **Trades:** every trade journaled automatically | **Stats:** by strategy, coin, timeframe and source |
| ![Agent memory: my rules and preferences](screenshots/04-agent-memory.png) | ![Telegram alerts with per-message switches](screenshots/05-telegram-alerts.png) |
| **Agent memory:** my rules, read in every conversation | **Telegram:** real-time alerts, each one switchable |

<!-- Add real screenshots here: agent answering a chart, Bot page scanning, Telegram messages on the phone. -->

## Architecture

```mermaid
flowchart LR
  subgraph Client["Client"]
    U(["Trader<br/>web + mobile browser"])
    TG(["Telegram<br/>on the phone"])
  end
  subgraph Cloud["AlphaTrade AI"]
    WEB["Web app<br/>Next.js · Vercel"]
    API["API<br/>FastAPI · Render"]
    BOT["Trading worker<br/>scanner · risk · orders · exits"]
    AG["AI agent<br/>LLM router · RAG · vision · voice"]
  end
  subgraph Data["Data"]
    PG[("PostgreSQL<br/>trades · journal · strategies")]
    VDB[("Qdrant<br/>knowledge vectors")]
    RD[("Redis<br/>rate limits · sessions")]
  end
  subgraph Markets["Markets"]
    MD["Binance / Bybit<br/>live market data"]
    EX["BloFin exchange<br/>orders · fills · balance"]
  end
  U --> WEB --> API
  API --> AG
  AG --> VDB
  API --> PG
  API --> RD
  BOT --> PG
  BOT --> MD
  BOT --> EX
  BOT --> TG
  TG -->|"Take / Skip"| BOT
```

The **web app**, the **API** and an independent **trading worker** share one database. The worker runs on its own, 24/7. Only one worker instance can trade at a time, and every order passes layered safety checks first.

## How a trade happens

```mermaid
sequenceDiagram
  autonumber
  participant M as Market data
  participant S as Scanner
  participant R as Rules & risk
  participant X as Exchange
  participant J as Journal
  participant T as Telegram
  M->>S: Candle closes (15m / 30m / 1h)
  S->>S: Check my strategies on 5 assets
  S->>R: Setup confirmed
  R->>R: Strategy rules, 1% risk, daily stop, kill switch
  alt any check fails
    R->>J: Skip, and record why
  else all checks pass
    R->>X: Entry + stop placed together
    R-->>T: "Trade opened"
    loop every few seconds
      X->>X: Take profit in steps, trail the rest
    end
    X-->>J: Fills, fees and P&L
    J->>J: Automatic trade review
    J-->>T: "Trade closed" with $ and R
  end
```

## How strategies improve

```mermaid
flowchart LR
  I["💡 Idea or refinement<br/>from charts and journal"] --> B["🔬 Backtest<br/>3 years · fees · blind year"]
  B -->|fails| X["❌ Rejected early<br/>no money at risk"]
  B -->|passes| D["🧪 Demo trading<br/>live market, small risk"]
  D --> J["📓 Journal + review<br/>every trade measured"]
  J --> A["🧠 AI agent + trading profile<br/>what works, what doesn't"]
  A --> I
```

## How the AI agent answers

```mermaid
flowchart LR
  Q(["My question<br/>+ chart or PDF"]) --> AG{{"AI agent"}}
  K["📚 My documents<br/>playbook · risk rules · notes"] --> AG
  ME["🧠 Memory<br/>my rules and lessons"] --> AG
  P["📈 Trading profile<br/>my Take / Skip record"] --> AG
  H[("Trade history<br/>and live settings")] --> AG
  AG --> A["Answer with sources<br/>and real numbers"]
  AG -.->|"advice only"| N["Never places orders<br/>or changes settings"]
```

## Engineering quality

| | |
| --- | --- |
| **Testing** | ~7,700 automated tests across backend and frontend, plus evaluation suites for the AI agent, retrieval and guardrails |
| **Reliability** | 24/7 health monitoring with Telegram paging, automatic recovery of the trading worker, and rate-limit budgets for market data |
| **Security** | Two-factor sign-in, every record scoped to its owner, and secrets only in environment variables |
| **Safety** | Layered checks before any order; real-money trading impossible to reach by configuration mistake |
| **Traceability** | Every trade is linked from market data to setup, plan, order, fills and review |

## Tech stack

| Layer | Technology |
| --- | --- |
| Web app | Next.js, React, TypeScript, Tailwind CSS, Recharts · Vercel |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic, LangGraph · Render |
| Data | PostgreSQL, Redis, Qdrant |
| AI | LLM and embeddings behind a model router · RAG · vision · voice |
| Integrations | Binance and Bybit market data · BloFin exchange · Telegram |
| Quality | Pytest, Ruff, mypy, ESLint, Vitest, Playwright |

## What's next

- A **4h-trend filter** for the fastest strategy, already validated on three years of data.
- Refining entries and stops from my own hand-marked chart examples.
- **Real-money readiness**, only after each strategy has enough demo trades to confirm its backtest.

## Read more

- [Architecture](docs/architecture.md)
- [3-year backtest report](docs/strategies/backtest_report_2026-11-26.md) ([PDF](docs/strategies/backtest_report_2026-11-26.pdf))
- [Strategy rules](docs/strategies/strategy_spec_v1.md) ([PDF](docs/strategies/strategy_spec_v1.pdf))
- [SFP research](docs/strategies/sfp_research_round3.md)
- [Limitations and roadmap](docs/limitations_roadmap.md)

## Code access

The source code is private. For an interview or a technical review, I'm happy to grant temporary read access to the full repository, with its history, tests and CI. Reach out on LinkedIn.

---

<sub>Runs on a demo account. Not financial advice. © 2026 Sofien Fejji. All rights reserved. See <a href="LICENSE">LICENSE</a>.</sub>
