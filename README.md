<p align="center"><img src="screenshots/00-banner.png" alt="AlphaTrade AI: your trading, with a system" width="100%"></p>

<p align="center">
<img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
<img alt="Next.js" src="https://img.shields.io/badge/Next.js-000000?logo=nextdotjs&logoColor=white">
<img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white">
<img alt="AI agents" src="https://img.shields.io/badge/AI%20agents-RAG%20%7C%20vision%20%7C%20memory-8B5CF6">
<img alt="Agentic engineering" src="https://img.shields.io/badge/agentic-engineering-F97316">
<img alt="Evals" src="https://img.shields.io/badge/evals-agent%20%7C%20RAG%20%7C%20guardrails-10B981">
<img alt="Telegram" src="https://img.shields.io/badge/Telegram-real--time%20alerts-26A5E4?logo=telegram&logoColor=white">
</p>

<p align="center"><b>An AI trading copilot with two modes, autonomous and manual, an AI agent that learns how I trade,<br>and one dashboard that journals and measures every trade. Designed, built and run end to end.</b></p>

> [!NOTE]
> This is the **public showcase** of AlphaTrade AI. The source code is private; **code access is available on request** for interviews and technical reviews.

---

## From gut feeling to a system

I used to trade on gut feeling. Early wins, a lot of confidence, and then the market took it all back. The setups weren't the problem. The problem was **no system**: no rules I actually followed, no journal, no way to know what really worked, and hours spent staring at charts.

**AlphaTrade AI is that system.** Every trade has a reason, a plan, a stop and a review. Every strategy is tested before it trades. An AI agent learns how I trade and keeps me honest.

![Dashboard: performance KPIs, P&L calendar, performance score and equity curve](screenshots/01-dashboard.png)
<sub>Screenshots show synthetic sample data, not a real account.</sub>

## Two ways to trade

| 🤖 **Autonomous mode** | ✋ **Manual mode** |
| --- | --- |
| The bot watches the markets **24/7**, applies my strategies on every candle and trades only when every rule passes. It manages each position itself: stop, take-profit steps and trailing exit. | I trade by hand on my **real account**. Every trade is **mirrored read-only into the same journal**, kept apart from the bot's demo results, so my own trading gets the same reviews and stats. |

Both modes share the same **risk management, journal, dashboard, Telegram alerts and AI agent**.

## What it changed

| | Before | With AlphaTrade AI |
| --- | --- | --- |
| ⏱️ **Screen time** | Hours a day watching charts | **Near zero.** The bot watches the markets **24/7** and checks for setups **about every 60 seconds** |
| 📲 **Staying informed** | Constantly checking charts and the exchange | **Real-time Telegram messages** when a trade opens or closes, plus a daily summary and a monthly review |
| 🧭 **Discipline** | Rules bent in the moment | **Every rule checked on every trade.** A setup that fails a check is skipped, with the reason recorded |
| 🛡️ **Risk** | Decided by feel | **Systematic risk management** on every trade, with automatic safeguards at trade, day and account level |
| 📓 **Journaling** | Rarely, and only the good trades | **Every trade journaled automatically**, bot and manual, with an automatic post-trade review |
| 🧠 **Learning from mistakes** | The same mistakes, again | An **AI agent that learns from my behaviour**: it remembers my lessons, tracks which of my decisions pay off, and calls me out before I repeat a mistake |
| 🔬 **Strategy decisions** | Based on the last few trades | Based on **44,000+ historical setups**, with every change **pre-registered** and judged on **data it never saw** |
| 📊 **Knowing where I stand** | Guesswork | **One dashboard:** equity curve, P&L calendar, win rate, profit factor, a performance score, and stats per strategy |

**Results so far:** the strategies running on the bot are **profitable so far** on the demo account. Markets change, so the strategies keep evolving, and **I refine them inside the app** with no code and no redeploy.

## Features

**🤖 Autonomous trading bot**
- Watches the markets **24/7 on several timeframes** and confirms setups on closed candles.
- Manages every position end to end: **stop at entry**, profits taken **in steps**, and a **trailing** exit.
- Strategies, markets, timeframes and risk settings can be changed **in the app at any time**.

**✋ Real-money trading, same discipline**
- My hand trades on my **real account** are **mirrored read-only** into the same journal: entry, exit, size, fees, funding and P&L, straight from the exchange, including past trades.
- A **Demo / Bot / Real money** switch keeps each account's stats apart, so real money and the bot's demo results never mix.
- **Liquidations and full-margin losses are flagged automatically**, using the exchange's own records, and shown separately in the stats.
- The agent reads them too, so its advice and warnings are based on how I actually trade with real money. It remembers costly lessons and **warns me before I repeat them**.

**🧠 An AI agent that learns how I trade**
- **Chat**, **chart screenshots** and PDFs.
- Answers from **my own playbook, rules, notes and trade history**, with citations (RAG).
- **Memory:** my rules, preferences and lessons, read in every conversation. I correct and refine them as I go.
- **Trading profile:** learns from my behaviour by comparing the setups I'd take with the ones I'd skip, and shows which instincts make money.

**📓 Journal & analytics**
- Every trade journaled with an **automatic post-trade review**.
- Dashboard KPIs, a **P&L calendar**, an **equity curve** and a **performance score**.
- Stats by **strategy, market, timeframe and source** (bot or manual).

**🔬 Research & backtesting**
- The bot's own strategy code is replayed on **7 years of market data** (2020–2026), with fees and slippage included.
- Every test is **pre-registered**: the variants and the pass rule are written down before any result exists.
- Settings are chosen on one period and judged on data they never saw: a **blind year**, then **four more years** (2020–2023).
- Weak ideas are caught early and **switched off or rebuilt**, before any real money is at risk.
- Example: a **higher-timeframe trend filter**, found in research and validated on three years of data, now guards the fastest strategy live.

**📲 Real-time Telegram**
- Trade opened and closed, a daily summary and a **monthly review with lessons**.
- **One-tap Take / Skip** ratings on setups, which feed the agent's trading profile.
- Each message can be switched on or off; safety alerts are always on.

**🛡️ Risk management**
- Risk limits per trade, per day and per account, a **kill switch**, and a **backup stop** held at the exchange.
- **The bot can't trade real money**: that stays off by design until the data proves a strategy.
- My real account is connected **read-only**: the system can see my trades but can never place, change or cancel one.

## A closer look

| | |
| --- | --- |
| ![Trades: every bot and hand trade with strategy, prices, fees and P&L](screenshots/02-trades.png) | ![Stats by strategy, market and source](screenshots/03-stats-by-strategy.png) |
| **Trades:** every trade journaled automatically | **Stats:** by strategy, market, timeframe and source |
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
    AG["AI agent<br/>LLM router · RAG · vision · memory"]
  end
  subgraph Data["Data"]
    PG[("PostgreSQL<br/>trades · journal · strategies")]
    VDB[("Qdrant<br/>knowledge vectors")]
    RD[("Redis<br/>rate limits · sessions")]
  end
  subgraph Markets["Markets"]
    MD["Binance / Bybit<br/>live market data"]
    EX["BloFin demo<br/>bot orders · fills"]
    LV["BloFin real account<br/>my trades · read-only"]
  end
  U --> WEB --> API
  API --> AG
  AG --> VDB
  API --> PG
  API --> RD
  BOT --> PG
  BOT --> MD
  BOT --> EX
  BOT -->|read-only| LV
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
  S->>S: Check my strategies on every market
  S->>R: Setup confirmed
  R->>R: Strategy rules and risk limits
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
  I["💡 Idea or refinement<br/>from charts and journal"] --> B["🔬 Backtest<br/>7 years · fees · unseen data"]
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

## How it's built: agentic engineering

AlphaTrade AI was built with an **agentic engineering workflow**: several AI coding agents work in parallel on separate branches, and **every change is reviewed and tested before it ships**.

| | |
| --- | --- |
| **AI evaluations** | Evaluation suites for the AI agent's answers, retrieval quality (RAG) and guardrails, run against curated datasets |
| **Independent reviews** | Every change gets an independent review by a separate AI reviewer, focused on correctness and security, plus a full code and safety audit of the trading paths |
| **Automated testing** | **10,700+ automated tests** (9,300+ backend, 1,350+ frontend), with CI gates on every change |
| **Reliability** | 24/7 health monitoring with Telegram paging and automatic recovery of the trading worker |
| **Security** | Two-factor sign-in, every record scoped to its owner, and secrets only in environment variables |
| **Safety by design** | Layered checks before any order; the bot can't reach real money through a configuration mistake, and the link to my real account is read-only |
| **Traceability** | Every trade is linked from market data to setup, plan, order, fills and review; every AI answer is tied to a versioned prompt |

## Tech stack

| Layer | Technology |
| --- | --- |
| Web app | Next.js, React, TypeScript, Tailwind CSS, Recharts · Vercel |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic, LangGraph · Render |
| Data | PostgreSQL, Redis, Qdrant |
| AI | LLM and embeddings behind a model router · RAG · vision · memory |
| Integrations | Binance and Bybit market data · BloFin (bot on demo, my real account read-only) · Telegram |
| Quality | Pytest, Ruff, mypy, ESLint, Vitest, Playwright |

## What's next

- **Rebuilding the fastest strategies from my own hand-marked charts**: research showed the coded version of one setup doesn't match how I trade it, so the rule is rewritten with the AI agent and re-tested on unseen data.
- **Live A/B trials on demo**, such as stop management after the first take-profit, checked against the backtest before they're kept.
- **Letting the bot trade real money**, only after each strategy has enough demo trades to confirm its backtest.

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
