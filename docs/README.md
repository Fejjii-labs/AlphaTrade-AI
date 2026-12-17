# AlphaTrade documentation

Start here. There are about 200 documents in this folder. Most are dated design records and evidence kept for history. This page lists the ones that describe the system as it is today.

## For a reviewer (about 20 minutes)

1. [README](../README.md): what AlphaTrade is, what the demo bot trades, how a trade happens, the AI agent.
2. [Architecture](architecture.md): system, trading loop, safety layers, Agent, operations (Mermaid diagrams).
3. [Current status](current_status.md): what runs on staging today, with dates.
4. [3-year backtest](strategies/backtest_report_2026-11-26.md): how strategies are chosen (blind test year).
5. [Limitations and roadmap](limitations_roadmap.md): what isn't done, and why real money is off.

## Product and trading

| Topic | Document |
| --- | --- |
| Strategy rules (Nested, D-line, SFP) | [Strategy spec](strategies/strategy_spec_v1.md) |
| How the bot executes on BloFin demo | [Governed BloFin demo execution](governed_blofin_demo_execution.md) · [Autonomous BloFin demo execution](autonomous_blofin_demo_execution.md) |
| Risk rules, kill switch, daily stops | [Risk management](risk_management.md) · [Paper exit monitor](paper_exit_monitor.md) |
| Research | [3-year backtest](strategies/backtest_report_2026-11-26.md) · [1-year backtest](strategies/backtest_report_2026-11.md) · SFP rounds [1](strategies/sfp_research_round1.md), [2](strategies/sfp_research_round2.md), [3](strategies/sfp_research_round3.md) |
| Telegram alerts | [Alerts](alerts.md) · [Notification policy](telegram_notification_policy_v2.md) |
| Journal and trade review | [Trades journal (BloFin demo)](blofin_demo_trades_journal.md) · [Demo hand-trade mirror](blofin_demo_manual_mirror.md) · [Live manual-trade journal (read-only, real money)](blofin_live_manual_journal.md) |

## AI agent

| Topic | Document |
| --- | --- |
| How the Agent works and stays grounded | [Agent workflow](agent_workflow.md) |
| Knowledge retrieval (RAG) | [Retrieval](rag_system.md) |
| Trading profile | [Trading profile](agent_trading_profile.md) |
| Evaluation of Agent answers | [Evaluation](evaluation.md) |

## Engineering

| Topic | Document |
| --- | --- |
| Run it locally | [Local setup](local_setup.md) |
| Deploy (Render + Vercel) | [Deployment](deployment.md) · [Rollback runbook](deploy_rollback_runbook.md) |
| Security and sign-in | [Security](security.md) · [Two-factor sign-in](auth_two_factor.md) |
| Guest demo sandbox ("Try the demo") | [Guest demo](guest_demo.md) |
| Monitoring | [Observability](observability.md) · [Outside monitoring (`/health/deep`)](outside_monitoring.md) |
| Tests and CI | [Local CI](ci-local.md) |
| Code audit (26 Nov 2026) | [Audit](audits/audit_2026-11-26.md) |
| Audit (1 Dec 2026): security, trading, UI, agent | [Audit index](audits/2026-12-01/README.md) |
| Strategy refinement plan (1 Dec 2026) | [Plan](strategies/refinement_plan_2026-12-01.md) |
| Diagrams (SVG + Mermaid sources) | [Diagrams](diagrams/README.md) |

## Presentation

[Demo script](demo_script.md) · [Reviewer presentation](reviewer_presentation.md) · [Technical walkthrough](interview_package.md) · [Technical Q&A](technical_qa.md)

## Everything else

Files named after a ticket or phase (for example `AT0xx_…`, `phase6_…`, `slice_70_…`), dated evidence (`…_2026xxxx.md`) and the `agent-reports/`, `reviewer_wave/` and `redesign/` folders are historical records. They describe how the system got here and may not match today's behaviour. When they disagree with the documents above, the documents above win.
