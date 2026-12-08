<p align="center"><img src="screenshots/00-banner.png" alt="AlphaTrade AI: your trading, with a system" width="100%"></p>

<p align="center">
<img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
<img alt="Next.js" src="https://img.shields.io/badge/Next.js-000000?logo=nextdotjs&logoColor=white">
<img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white">
<img alt="AI agents" src="https://img.shields.io/badge/AI%20agents-RAG%20%7C%20vision%20%7C%20memory-8B5CF6">
<img alt="Agentic engineering" src="https://img.shields.io/badge/agentic-engineering-F97316">
<img alt="Evals" src="https://img.shields.io/badge/evals-agent%20%7C%20RAG%20%7C%20guardrails-10B981">
<img alt="Telegram" src="https://img.shields.io/badge/Telegram-co--pilot%20%7C%20real--time%20alerts-26A5E4?logo=telegram&logoColor=white">
<img alt="Research: pre-registered, unseen data" src="https://img.shields.io/badge/research-pre--registered%20%7C%20unseen%20data-64748B">
</p>

<p align="center"><b>An AI trading copilot I designed, built and run end to end, in one app: trading, journal, strategies, research and real-time tracking.<br>An autonomous bot trades my strategies on a demo account, my real trades are mirrored read-only, an AI agent learns how I trade,<br>a Telegram co-pilot answers me in plain words, and a nightly research lab tests every new rule idea before it can reach the bot.</b></p>

<p align="center"><b>35</b> rule ideas tested &nbsp;·&nbsp; <b>0</b> passed so far &nbsp;·&nbsp; locked unseen data <b>never opened</b> &nbsp;·&nbsp; <b>44,000+</b> backtested setups</p>

> [!NOTE]
> This is the **public showcase** of AlphaTrade AI. The source code is private. **Code access is available on request** for interviews and technical reviews: reach out on LinkedIn.

<p align="center"><a href="https://alphatrade.sofienfejji.com/login"><b>👉 Try the live demo</b></a> &nbsp;·&nbsp; click <b>Try the demo</b> on the sign-in page. No account needed.</p>

---

## From gut feeling to a system

I used to trade on gut feeling. Early wins, then the market took them back. The setups were not the problem. The problem was **no system**: no rules I followed, no journal, and hours in front of charts.

**AlphaTrade AI is that system.** Every trade has a reason, a plan, a stop and a review. Every strategy is tested before it trades.

![Dashboard: performance KPIs, P&L calendar, performance score and equity curve](screenshots/01-dashboard.png)
<sub>Screenshots show synthetic sample data, not a real account.</sub>

## What it changed

| | Before | With AlphaTrade AI |
| --- | --- | --- |
| ⏱️ **Screen time** | Hours a day watching charts | The bot watches **5 markets on several timeframes, 24/7**. I only react to Telegram messages |
| 📲 **Staying informed** | Checking charts and the exchange all day | A Telegram message when a trade opens or closes, and **the moment a take-profit step fills or the stop moves**, with the P&L locked in and what is left |
| 💬 **Asking questions** | Opening the app and digging through tabs | A **Telegram co-pilot**: I ask "how are my strategies doing this month?" or "tell me when SOL hits 145" in plain words, and it answers from my own data |
| 🧭 **Discipline** | Rules bent in the moment | **Every rule checked on every trade.** A setup that fails a check is skipped, with the reason recorded |
| 🛡️ **Risk** | Decided by feel | Fixed risk per trade, a daily loss lock, an account equity stop and a kill switch |
| 📓 **Journaling** | Rarely, and only the good trades | **100% automatic**, bot and real money, with the exchange's own figures. 398 real-money trades imported since September, with no manual entry |
| 🔍 **Learning from losses** | The same mistakes, again | A **weekly loss review**: every losing or break-even bot trade is analysed automatically and summarised in the app and on Telegram |
| 💡 **Insight** | Guesswork | The journal showed that a few over-sized, high-leverage trades caused almost all my losses, while the rest of my trading was positive. Those trades are now **flagged automatically**, and the agent warns me before similar positions |
| 🔬 **Strategy decisions** | Based on the last few trades | Tested on **44,000+ historical setups**. New ideas are **pre-registered** and judged on **data they never saw**. A **nightly AI research loop** looks for improvements, and nothing changes without my approval |

**Results so far:** the bot is net positive on demo so far. That is a small sample. The bot trades real money only after the stats validate each strategy.

## How it works

```mermaid
flowchart LR
  W["👀 Watch<br/>5 markets, 24/7"] --> C{"✅ Check<br/>every rule and<br/>risk limit"}
  C -->|a check fails| S["⏭️ Skip<br/>reason recorded"]
  C -->|all pass| T["🧪 Demo trade<br/>entry + stop together"]
  T --> X["🎯 Laddered exits<br/>TP1 · TP2 · TP3 · runner"]
  X --> N["📲 Telegram<br/>every fill and stop move"]
  N --> R["📓 Review<br/>journal + analytics"]
```

1. **Watch.** A separate trading worker scans 5 markets on several timeframes, 24/7, and confirms setups on closed candles. If the main market-data source blocks requests, it switches to a backup source on its own.
2. **Check.** Every strategy rule and risk limit is checked. A failed check means a skip, with the reason recorded.
3. **Trade.** On the demo account, the entry and the stop are placed together. Profits are taken in steps, with a trailing runner.
4. **Mirror.** My real-money trades are read through a separate read-only client and journaled next to the bot's, kept apart.
5. **Review.** Every trade gets an automatic review. Telegram keeps me informed. The AI agent answers from my own playbook and history.

Diagrams: [system architecture](screenshots/06-system-architecture.png) · [trade workflow](screenshots/07-trade-workflow.png) · [AI agent answer flow](screenshots/08-agent-grounding.png) · full write-up in [docs/architecture.md](docs/architecture.md).

<details>
<summary><b>System overview</b></summary>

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
  TG -->|"Take / Skip · questions<br/>alerts · instructions"| BOT
  BOT -.->|co-pilot answers| AG
```

</details>

## Features

**🤖 Autonomous trading bot**
- 46 strategy versions from three families: D-line breakouts, Nested trend continuation and SFP (swing failure).
- The entry and the stop are placed together. Profits are taken in steps, with a trailing runner.
- Take-profit orders **rest on the exchange**, so a quick wick fills them. A backup stop is held there too.
- Strategies, markets, timeframes and settings change **in the app**, with no code and no redeploy.

**✋ Real-money trades, mirrored read-only**
- My hand trades are journaled automatically: entry, exit, size, fees, funding and P&L, straight from the exchange.
- A **Demo / Bot / Real money** switch keeps each account's results apart.
- Liquidations and full-margin losses are **flagged automatically** and shown separately in the stats.

**🧠 An AI agent that learns how I trade**
- Answers from **my own playbook, rules, notes and trade history** (RAG), with citations.
- Reads **chart screenshots** and PDFs. Saved documents are categorised automatically.
- **Memory:** up to 50 confirmed notes, read in every conversation. It warns me before I repeat a costly mistake.
- **Trading profile:** learns from my Take / Skip ratings, my real trades and my reviews.
- **Advice only:** the model has no tools. Any action is a draft that I confirm separately.

**📓 Journal and analytics**
- Every trade journaled with an **automatic post-trade review**.
- A **weekly loss review** that explains what went wrong in each losing or break-even bot trade.
- Dashboard KPIs, a P&L calendar (hover a day to see its trades), an equity curve and stats by strategy, market, timeframe and source.
- Installable on the phone's home screen like an app.

**💬 Telegram co-pilot**
- **Plain-language chat** with the system: account size, recent trades and each strategy's last 30 days, answered from my own data.
- **Market alerts** in a sentence: price levels, volume spikes, support and resistance. Notify only, they never trade.
- **Watchlist and strategy control** from the chat ("watch SOL instead of TAO", "turn off Nested on XRP"), each with an **Undo** button.
- **Trade instructions for the demo account** in plain words ("long ETH at 2,850, stop 2,790"), with optional conditions on volume, funding or open interest. Built behind switches and being turned on step by step. Real money stays refused.

**📲 Telegram alerts**
- Trade opened and closed, with $ P&L and R.
- **Instant updates** when a take-profit step fills or the stop moves.
- A daily summary, the weekly loss review and a monthly review with lessons.
- One-tap **Take / Skip** ratings that feed the agent's trading profile.
- Each message can be switched off. Safety alerts are always on.

**👀 [Try the demo](https://alphatrade.sofienfejji.com/login)**
- A **guest mode** gives each visitor their own sandbox with sample data. My real data is never shown.
- The demo is for getting a feel for the app and its features. The **AI agent chat is switched off in the demo** for security and cost reasons; the screenshots below show it at work.

## A closer look

| | |
| --- | --- |
| ![Trades: every bot and hand trade with strategy, prices, fees and P&L](screenshots/02-trades.png) | ![Stats by strategy, market and source](screenshots/03-stats-by-strategy.png) |
| **Trades:** every trade journaled automatically | **Stats:** by strategy, market, timeframe and source |
| ![Agent memory: my rules and preferences](screenshots/04-agent-memory.png) | ![Telegram alerts with per-message switches](screenshots/05-telegram-alerts.png) |
| **Agent memory:** my rules, read in every conversation | **Telegram:** real-time alerts, each one switchable |

## Research lab in the app

The research lab is part of the app, not a script on my laptop. It has three tabs.

| | |
| --- | --- |
| 📊 **Day review** | Every setup the bot spotted that day, on interactive charts (15m, 30m, 1h, 4h). For each one: the trade the rules would have placed, the replayed result in R, or the reason it was skipped. I mark each one **Good call** or **Bot was wrong** |
| 💡 **Ideas** | I describe a rule change in plain words. An AI drafts a precise, testable version, I confirm it, and the lab tests it that night |
| ⚖️ **Results** | Every test, with charts of the same trade under the current rules and under the idea, the losing trades it saved, the winning trades it broke, and breakdowns by market, period and timeframe. An idea that passes gets an **"Ask to apply to the bot"** request. Nothing goes live without my approval |

<sub>In the demo, the research lab is view-only and shows synthetic sample data.</sub>

## How I test strategies

- **Real code, real costs.** Backtests replay the bot's own strategy code, with fees and slippage, on 44,000+ historical setups (2023–2026). Settings are chosen on two years and judged on a blind year.
- **Pre-registered.** The variants and the pass rule are written down before any result exists. Then they are judged on 2020–2023 data that no earlier choice saw.
- **Failures count.** On 2 Dec 2026, two fast Nested timeframes failed the unseen-data test. They are being rebuilt from my own hand-marked charts, not tuned until they pass.
- **Nightly AI research loop**, inspired by the "autoresearch" idea. Each night an AI agent proposes small rule changes. A fixed harness scores them on two years of trades. Only ideas that pass are confirmed once on locked, unseen 2020–2023 data. Every run is logged on a leaderboard, and nothing reaches the bot without my approval.
- **First finding**, from a research harness for failed trades: exits were not the weak point. Most losing trades never reach the first target, so the work moved to entries.

**Methods behind it, the same ones used to keep machine-learning research honest:**

| | |
| --- | --- |
| 🤖 **Autonomous research agents** | AI agents run the experiments overnight, autoresearch-style, in a sandbox: offline, no keys, and no way to edit the test bench, the data or the pass rule |
| 📝 **Pre-registration** | Each hypothesis and its pass rule are written down before any result exists |
| 🔒 **Locked out-of-sample data** | 2020–2023 is held back. Each idea gets one try on it, and the runner refuses a second |
| ⚖️ **Paired comparison** | Every idea is compared with the live rules trade by trade, with a 95% confidence interval, and must win in most periods, not just on average |
| 💸 **Cost stress test** | Every result is checked at three slippage levels, with fees, so an edge that only exists without costs is rejected |
| 🧾 **Tamper-evident leaderboard** | Every run is logged, pass or fail, with a fingerprint of the exact rules and data used, so failed ideas cannot quietly disappear |
| 🔍 **Failure analysis** | Each idea reports which losing trades it saves and which winning trades it breaks |

### The nightly research loop

```mermaid
flowchart LR
  I["💡 Idea<br/>from me or the AI agent"] --> P["📝 Pre-registered<br/>hypothesis + pass rule<br/>written first"]
  P --> H["🔬 Two-year test<br/>2023-11 to 2025-10<br/>after costs"]
  H -->|fails| L["📋 Leaderboard<br/>every run logged"]
  H -->|passes| U["🔒 Locked holdout<br/>2020-01 to 2023-10<br/>used once"]
  U -->|fails| L
  U -->|passes| M["✅ My approval"]
  M --> D["🧪 Demo trading"]
```

**The pass rules are fixed in advance.**
- **Two-year test:** after fees and 3 bps slippage, an idea must add at least **+0.05R per trade** and beat the live rules in **both** yearly periods.
- **Locked holdout:** only for ideas that pass. It needs +0.05R per trade, the **whole 95% interval above zero**, and better results in **3 of 4** periods. Each idea gets one try.

### Research results so far

| Ideas tested | Runs | Passed | Locked holdout opened |
| :---: | :---: | :---: | :---: |
| **35** | **56** | **0** | **Never** |

![Every idea tested so far: gain per trade vs the live rules with 95% intervals, none above the +0.05R pass line](docs/research/research-results.svg)
<sub>Real results from the lab's leaderboard (development set, 3 bps slippage, latest run per idea), as of 7 Dec 2026.</sub>

> [!TIP]
> **Honest negatives: what failed, and what it taught me**
> - **Break-even after the first target** made results worse, not better.
> - **Runner variants** (different trails, time stops, bigger or smaller legs) and **five stop-after-TP1 variants** all failed.
> - **Structure-based stops** were rarely usable: a usable swing existed at only 26 of 427 first-target fills.
> - **New coins are tested before they trade.** When SOL and XRP joined the watchlist, the live strategies were backtested on three years of their history, with the bar set before the results were read. None earned "keep"; only Nested 1h is worth watching.
> - **The lesson:** about 7 in 10 losing Nested trades never reach the first target. The exits are not the weak point, so the work moved to **entries**.
>
> A rule I can't prove stays out of the bot. Rejecting ideas is the system working.

## How it's built

| | |
| --- | --- |
| **Agentic engineering** | Several AI coding agents (Claude Code, Cursor, Codex) work in parallel on separate branches. I own the product, the architecture and every merge decision |
| **Reviews and tests** | Every change gets an adversarial AI review and CI gates: lint, type checks on safety modules, unit, integration and end-to-end tests. 10,000+ automated tests in total |
| **AI evals** | Custom evals for answer quality, RAG retrieval (pass thresholds: recall@3 ≥ 0.80, MRR ≥ 0.70) and guardrails |
| **Audits** | Independent code and safety audits. The latest, on 1 Dec 2026, found 0 critical issues, and the top items were fixed within a day |
| **Safety** | **The bot can never trade real money.** That is refused in five independent layers. My real account is reached only through a separate client that can read, never trade. An account-level daily loss stop and a kill switch sit on top |
| **Data protection** | Trade history is append-only, protected in the database itself. A migration guard fails CI if a schema change would drop data. Each demo visitor gets an isolated sandbox that is cleaned up automatically. Two-factor sign-in |
| **Reliability** | 24/7 health monitoring with Telegram paging and automatic recovery. If the main market-data source blocks requests, the bot switches to a backup source on its own and shows which one it reads. Only one worker can trade at a time |
| **Traceability** | Every trade is linked from market data to setup, plan, order, fills and review. Every AI system prompt is versioned and fingerprinted (SHA-256), so each answer can be traced to the exact instructions it got |

## Tech stack

| Layer | Technology |
| --- | --- |
| Web app | Next.js, React, TypeScript, Tailwind CSS, Recharts · Vercel |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic, LangGraph · Render |
| Data | PostgreSQL, Redis, Qdrant |
| AI | Tiered LLMs and embeddings behind a model router · RAG · vision · memory |
| Integrations | Binance and Bybit market data · BloFin (bot on demo, my real account read-only) · Telegram |
| Quality | Pytest, Ruff, mypy, ESLint, Vitest, Playwright |

## What's next

- **Better entries.** The research loop showed most losing trades never reach the first target, so entries come first.
- **Telegram trade instructions on the demo account:** built, and being switched on step by step.
- **Rebuild the fast Nested timeframes** from my hand-marked charts, then re-test them on unseen data.
- **More demo evidence** for each strategy, and smarter runner exits, tested the same way before they go live.
- **Real money for the bot**, only once the stats validate each strategy.

## Read more

- [Architecture](docs/architecture.md)
- [3-year backtest report](docs/strategies/backtest_report_2026-11-26.md) ([PDF](docs/strategies/backtest_report_2026-11-26.pdf))
- [Strategy rules](docs/strategies/strategy_spec_v1.md) ([PDF](docs/strategies/strategy_spec_v1.pdf))
- [SFP research](docs/strategies/sfp_research_round3.md)
- [Limitations and roadmap](docs/limitations_roadmap.md)

---

<sub>Runs on a demo account. Not financial advice. © 2026 Sofien Fejji. All rights reserved. See <a href="LICENSE">LICENSE</a>.</sub>
