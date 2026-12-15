# Current status and evidence

**Refreshed:** November 30, 2026 (top section). Older sections below are kept as dated evidence; the October 24 section was refreshed October 24, 2026, 22:50 Europe/Berlin. **Repository:** [Fejjii-labs/AlphaTrade-AI](https://github.com/Fejjii-labs/AlphaTrade-AI) (moved from `Fejjii/AlphaTrade-AI`; older links below point at the original repository and are kept as historical evidence).

## Resting stepped-exit targets (code added December 2, 2026; flag off)

Audit H-2: stepped-exit targets were checked once per worker cycle at the last price, so a wick
that touched TP1 to TP3 between cycles was missed (the backtest fills on touch).
`GOVERNED_DEMO_LADDER_RESTING_TARGETS` (default **off**, not set on staging) rests each target as a
reduce-only limit order on BloFin demo. It has not been run against BloFin demo yet; the
activation checks are in `docs/governed_blofin_demo_execution.md` (section "Resting stepped-exit
targets"). With the flag off, behaviour is unchanged.

## Status as of November 30, 2026

Checked on Render staging and BloFin demo on November 30, 2026.

- **Strategies on demo** (staging settings, 30 Nov):

| Strategy | Charts | Risk | Notes |
| --- | --- | --- | --- |
| Nested | 30m, 1h (all 5 coins); 15m (ETH, ZEC, TAO) | 1% | Stage N2+; stepped exits; backup stop on BloFin |
| D-line | 1h | 1% | Minimum stop 1.5%; D-line 30m switched off on 30 Nov |
| SFP | 1h | 0.25% | Forward test since 28 Nov; stops itself at −8R, or if negative after 50 trades |

- **Trading list:** 46 strategies.
- **Scanner:** checks every strategy about every 60–70 s and confirms setups on closed candles.
- **Worker memory:** about 280 MB of 512 MB.
- **Bot trades so far:** 7, all on 25–26 Nov:
  - 4 Nested 15m (3 wins).
  - 3 D-line 30m (1 win).
  - Net +$7.6k on the demo account.
  - None since 27 Nov: first 1h-only, then rule refusals.
- **Merged on 29–30 Nov:**
  - alert on/off switches (#573);
  - the Agent's trading profile (#574);
  - images and documents in Agent chat (#575);
  - a fresh fill price for Nested and D-line, which fixed setups skipped as stale (#576);
  - stop management keeps running for stepped-exit trades (audit H-3, #577).
- **Research added 30 Nov:** Nested 15m by coin over three years. The blind year is negative on all five coins. Without BTC and HYPE, and with the 4h trend only, it's +11.9R over three years. The 4h-trend filter is being built.
- **Open audit items:** M-2, M-4 and M-14 (medium).

## Status as of November 27, 2026

Checked on Render staging and BloFin demo (read-only) on November 27, 2026.

- **What runs:** the autonomous bot trades the BloFin **demo** account through the
  staging worker. Real trading is off on both services. The safety flags staging
  runs are in the [flags table](governed_blofin_demo_execution.md#staging-flags-recorded-27-nov-2026);
  the scope of the demo bot is in
  [current scope](governed_blofin_demo_execution.md#current-scope-updated-27-nov-2026).
- **Strategies on demo:** D-line (1h, minimum stop 1.5%) and Nested (1h, stepped
  exits: TP1 at 0.75R, TP2 at the first level, backup stop on BloFin, break-even
  off). SFP is paused after research rounds 1 and 2.
- **Recent demo closes (BloFin realised P&L):** ZEC +$7,075.67; BTC −$1,283.81 (the
  backup stop fired on BloFin); HYPE −$1,154.70; TAO −$461.43; SOL −$1.58 (a manual
  test of the backup stop).
- **Telegram:** trade opened, trade closed and a daily summary (with a weekly block
  and a month in review on the 1st). Setup alerts are muted. Safety pages: trade
  protection failed, position mismatch, worker part failing, database storage high.
- **Data:** retention is on (scan data about 24 h, audit logs 90 days unless
  referenced, trades kept). Postgres: 1 GB disk, about 47% used on November 27.
- **Fixes merged November 26–27:** audit C-1, H-1 to H-9, M-1, M-7 to M-9, M-11 to
  M-13 (PRs #526 to #547), trade review (#536), monthly lessons (#540). Open items
  from the audit are in [the audit](audits/audit_2026-11-26.md).

## Merged to main, November 4 to 8, 2026

This list was read from git history on main `485c54d0`. It records what is **implemented**. No deploy, runtime probe or CI run was done for it, so the deployed state of these changes on Render is **UNKNOWN** here.

| PR | Change | Operator note |
| --- | --- | --- |
| #435 | Unified Autonomous Trading settings page with bounds from the server (`GET /autonomous/settings/bounds`). | — |
| #436 | The account daily equity stop arms the organization kill switch (AT-ADR-152). See [paper exit monitor](paper_exit_monitor.md). | Threshold is 10%, pinned in `render.yaml` (#439). |
| #438 | The paper worker's emergency RSS ceiling is also checked during the startup grace. See [memory guard](paper_worker_memory_watchdog.md). | — |
| #439 | Ten more API operator settings are `sync: false`, so Blueprint syncs no longer reset them. A test classifies every `render.yaml` key. | Org trading settings were already in Postgres. |
| #440 | Telegram and BloFin demo mode can coexist. A refusal now names the missing demo gate. See [autonomous demo execution](autonomous_blofin_demo_execution.md#telegram-alongside-blofin-demo-mode-440). | — |
| #441 | Trades (`/journal`) lists recorded trades as a table. | Frontend only. |
| #443 | Fable 5.1 audit remediation. | Smoke scripts now need `SMOKE_PASSWORD` and have no fallback. |
| #444 to #448 | Login throttle per email, uvicorn log redaction, Telegram enrollment limiter and role check, org filters that fail closed, and cross-org 404s with validated correlation ids. See [security](security.md#hardening-november-2026). | — |
| #449 | Runtime-log retention windows in hours (24 h minimum, error events 72 h). Off and dry-run by default. See [runbook](backup_restore_runbook.md#runtime-log-retention-h5-and-the-data-policy). | The old `RETENTION_*_DAYS` keys are silently ignored. Remove them before enabling retention. |

## Status as of October 24, 2026

**Main:** [`df09c22d`](https://github.com/Fejjii-labs/AlphaTrade-AI/commit/df09c22d91be5de853098afd36504d26ae106296) (#324). Recent merges: #310 journal owner checks, #321 bounded chat market retrieval and readiness alerting, #322 voice quota lazy init, #323 autonomous switch gated on org membership role.

| Area | Observation (direct checks on Oct 24 unless noted) | Remaining limit |
| --- | --- | --- |
| Render staging API `alphatrade-api-staging` | Live on `df09c22d`, deploy trigger `new_commit` (push auto-deploy proven after the Render GitHub app was installed on Fejjii-labs). | Legacy duplicate `ai-alphatrade-api-staging` was deleted on 2026-10-29; `alphatrade-api-staging` is the only staging API. |
| Render paper worker | Live on `df09c22d` (`new_commit`). `/health/paper-worker`: fresh, `autonomy_mode=internal_paper`, `real_trading_enabled=false`, org kill switch inactive. | No automatic paper trade observed yet after arming. Three AT014 test orgs still hold active kill switches and make the top-level `kill_switch` block read active. |
| Readiness | `/health/ready`: `status=ready`, `degraded_providers=[]`. Staging scripts exit non-zero on degraded status ([ready_health.py](../scripts/lib/ready_health.py), #321). | Scripts are run manually; there is no scheduled alerting job. |
| Market data | Binance public and Binance USD-M perpetual healthy. | Bybit secondary source configured but not reported on `/providers/status`; failover not observed. |
| Models | `openai-llm` healthy (gpt-6-luna); embeddings `degraded` until generation is verified. | Model-quality evaluation beyond offline suites. |
| Voice | GPT Live voice merged disabled (#315); $1 staging smoke passed Oct 23. New-org quota fix (#322). | Follow-ups in review: cancelled Live children and bounded shielded close (#326). Device/Safari/iOS acceptance unknown. |
| BloFin demo | Read-only sync OK. | Daily trade cap behaved as lifetime count ([#318](https://github.com/Fejjii-labs/AlphaTrade-AI/issues/318), fix in #325). Native order/fill/protection acceptance pending. |
| CI | Six jobs (backend, frontend, e2e-smoke, evaluation, docker-build, deployment-safety). #321 run 40099208349 executed e2e-smoke (58 passed) and evaluation (agent 16/16, RAG 5/5, guardrail 7/7). | [#316](https://github.com/Fejjii-labs/AlphaTrade-AI/issues/316): pre-existing red full backend suite (18 failures). Proposal Postgres tests skipped in CI until #327. |
| Real trading | Refused by [paper safety](../backend/src/app/core/paper_safety.py). | Unchanged, by design. |

## Historical baseline (October 7, 2026)

**Documentation inspection date:** October 7, 2026. **GitHub evidence check:** 15:32:19 Europe/Berlin (13:32:19 UTC).

**Main/source baseline:** [`b58bedae1baad82b36fd32b04d056372cac3c733`](https://github.com/Fejjii/AlphaTrade-AI/commit/b58bedae1baad82b36fd32b04d056372cac3c733), the merge of [PR220](https://github.com/Fejjii/AlphaTrade-AI/pull/220). The documentation branch starts from that commit. Local tree `9b36f0e1c681a2b3f5ec307e2da17bc124b5eba6` was verified against GitHub before editing.

## What each kind of evidence means

| Label | What it establishes |
| --- | --- |
| Implemented | The inspected source contains the path and its wiring. |
| Configured | A manifest/default declares an option; this does not establish active runtime state. |
| Deployed, supplied observation | The release supervisor reports a direct service/database check on the stated commit. This documentation pass did not repeat the live probe. |
| Demonstrated, supplied observation | The user reports an actual received notification, stored paper record or account-sync result. No private identifiers or raw payloads are reproduced. |
| Independently checked GitHub | Repository, PR, status or Actions metadata was read through GitHub during this task. |
| Recorded development evidence | A checked-in acceptance record or PR summary describes tests on its own base; these are not fresh live acceptance. |
| Pending / unknown / planned | Acceptance, runtime detail or broader product behavior is not established. |

## Deployment and demonstrated evidence

| Area | Evidence and provenance | Supported conclusion / remaining limit |
| --- | --- | --- |
| Current repository | GitHub main points to `b58beda`; PR220 is merged. | The owner-confirmed manual-demo implementation is part of main. |
| Render API | Supplied release observation: directly verified live on `b58beda`. | Reported deployed API baseline; no fresh runtime probe by this documentation task. |
| Render paper worker | Supplied release observation: directly verified live on `b58beda`. | Reported deployed worker baseline; worker arming and current dependency health remain separate observations. |
| PostgreSQL | Supplied release observation: migration `a6manualdemo001` applied. [Source migration](../backend/src/app/db/migrations/versions/a6manualdemo001_manual_demo_origin.py). | Reported schema baseline; current server version and restore readiness are not established. |
| Vercel | GitHub commit status is `success`, updated October 7 at 14:32:42 Europe/Berlin. [Deployment status target](https://vercel.com/alphatrade-ai/alpha-trade-ai/5ww5tiQg1Zv26h9YQJxhGnrCYEJC). | Deployment success for `b58beda`; not a browser end-to-end acceptance result. |
| Full release CI | [Run #783](https://github.com/Fejjii/AlphaTrade-AI/actions/runs/37622005520), exact SHA `b58beda`, `workflow_dispatch`, still **in progress** at this check. | Frontend, deployment-safety and Docker build jobs succeeded. Backend Ruff/format succeeded; complete backend acceptance step remains in progress. No full-suite pass claimed. |
| Ordinary CI | Runs [#781](https://github.com/Fejjii/AlphaTrade-AI/actions/runs/37621545658) and [#782](https://github.com/Fejjii/AlphaTrade-AI/actions/runs/37621569938) succeeded on `b58beda`. | Ordinary workflow success is distinct from complete backend acceptance. |
| Telegram | User-supplied operational evidence: a Watcher-generated notification was received. | Actual notification receipt was reported; universal notification reliability is not established. |
| Historical trade | User-supplied operational evidence: Nested BTC short has an internal paper fill and Journal. | A historical simulation record exists; it is not a native BloFin fill, a completed exchange exit or a profitability result. |
| BloFin account context | User-supplied operational evidence: demo account sync succeeded. | Read/account-context path demonstrated; native demo order execution acceptance is **not yet demonstrated**. |

The supplied operational observations have no separate timestamped capture in this checkout. Their inclusion records the evidence supplied for the October 7 package, not a claim that all events occurred on October 7. GitHub metadata is independently checked; Render/database/trade/Telegram/account-sync observations retain their supplied provenance. A compact [machine-readable snapshot](evidence/reviewer_status_2026-10-07.json) records the distinction.

## Implemented capability and current boundary

| Area | Source path | Boundary |
| --- | --- | --- |
| Six workspaces | [Navigation](../frontend/src/components/layout/navigation-config.ts). | Current authenticated browser/device acceptance needs actual captures. |
| Canonical paper continuation | [Runtime](../backend/src/app/runtime/canonical.py), [Watcher](../backend/src/app/workers/watcher_paper.py), [internal loop](../backend/src/app/services/automated_paper_loop.py). | Supported approved strategy, genuine setup, account, eligibility, risk and explicit authority required. |
| Entry policy | [Planned reward/risk](../backend/src/app/services/planned_reward_risk.py). | Prospective allocation-weighted gross 1R minimum; historical plans are not rewritten. |
| Agent grounding | [Interactive Agent](../backend/src/app/interactive_agent/), [recorded-trade guide](agent_recorded_trade_grounding.md), [historical setup guide](agent_historical_setup_explanation.md). | Bounded facts/context; exact historical lineage; prose cannot confirm or execute. |
| Knowledge | [Retrieval](../backend/src/app/interactive_agent/retrieval.py), [RagService](../backend/src/app/services/rag_service.py), [file import](knowledge_file_import.md). | Default Agent retrieval is lexical; Qdrant indexing/search is a separate path. |
| SFP | [Canonical evaluation policy](AT067_canonical_strategy_evaluation_policy.md), [recovery guide](sfp_candle_finalization_recovery.md). | Structural detection/research supported; authorized automatic SFP execution plan unsupported; fresh recovery acceptance pending. |
| Journal targets | [Projection/repair guide](journal_plan_target_repair.md). | Plan targets and Journal projection are separate; existing affected-row repair acceptance remains pending. Agent reads can expose a discrepancy without repairing it. |
| Manual BloFin demo | [Service](../backend/src/app/services/manual_demo_service.py), [acceptance procedure](manual_blofin_demo_acceptance.md). | Default-off, staging-only, owner-confirmed BTC MARKET, one 100% target. No limit orders, manual exit, complete exit/PnL/funding reconciliation or repeat-entry release. |
| Learning | [Promotion service](../backend/src/app/services/strategy_promotion.py). | Exact validation/paper evidence and human promotion; no silent self-modification. Manual demo tests are excluded from strategy validation/learning. |
| Voice | [Browser provider](../frontend/src/lib/voice/browser-voice-provider.ts). | Browser dictation/playback implemented; physical microphone/service/Safari/iOS acceptance unknown; server voice/image-analysis contracts unimplemented. |
| Real trading | [Permanent paper safety](../backend/src/app/core/paper_safety.py). | Real mode and enablement are refused by the inspected source. |

## Unknowns and final acceptance updates

Current resolved model identities, managed PostgreSQL/Redis/Qdrant versions, authoritative provider health, active Bybit failover, precise watchlist/strategy runtime state and comprehensive device acceptance were not observed here. A deployment status cannot resolve those questions.

Before presenting, read the existing CI #783 result and update its status **only from the result**. Fresh SFP recovery, the historical Journal target repair and native demo fill/protection acceptance need their own scoped records. Complete demo exit/outcome/funding support is an implementation gap, not merely a missing screenshot.

## Visual evidence and historical records

The main showcase uses rendered, source-verified diagrams. Existing screenshot sets are dated local/synthetic fixtures, sometimes with obsolete navigation or unavailable providers. They remain preserved but are not current product proof. [Authentic capture instructions](screenshots_checklist.md).

[Earlier closed-loop acceptance](evidence/full_paper_closed_loop_acceptance_001.json), its [verification campaign](evidence/full_paper_closed_loop_verification_001.json), [product acceptance](evidence/final_product_acceptance_001.json), historical release notes and exact-base handoffs retain their original verdicts and scope. Do not combine tests from different commits into a claim that today's full product passed.

Current reading order: [README](../README.md) → [presentation](reviewer_presentation.md) / [architecture](architecture.md) → [Agent](agent_workflow.md) / [retrieval](rag_system.md) → [deployment](deployment.md). [Reviewer evidence checklist](reviewer_evidence.md).
