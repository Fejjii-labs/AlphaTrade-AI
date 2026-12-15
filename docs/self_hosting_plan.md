# Self-hosting plan: anyone runs their own AlphaTrade copy

Status: PLAN FOR REVIEW. No code, settings or deploys changed. Owner decision of 9 Dec 2026:
option 1 (each person deploys and pays for their own copy). Option 2 (shared SaaS) is out of scope.
Paths and facts re-checked against `main` at `ee6a110d` (#710) on 15 Dec 2026; later changes are not covered.

## Summary (10 lines)

1. A copy needs: Render (API + worker + Redis), Vercel (website), Postgres, an AI key, a BloFin demo key, a Telegram bot.
2. Rough cost per copy: about **$25–80 / month** (estimate), most of it hosting plus AI usage.
3. The app side (sign-up, journal, strategies, chats) already works per organization; little changes there.
4. The trading side is pinned to Sofien by ~10 settings (org/user/account IDs, BloFin pins, Telegram chat).
5. `render.yaml` hard-codes Sofien's website addresses (CORS); that must become a per-copy setting.
6. A few prompts, risk-profile names and docs carry Sofien's name or personal rules; rename to "the owner".
7. Biggest new piece: a **first-run setup screen** that creates the owner and fills the pins, so nobody copies IDs by hand.
8. Safety stays as today: no real-money orders possible; real-money key read-only; demo first with caps.
9. Updates: copies are private forks of a release branch; migrations run on deploy and must stay backward-safe.
10. First milestone (about 6 small PRs): ONE friend runs a copy by following a written guide, with Sofien's help.

## 1. Inventory: where the code assumes the single owner

### Must change for a copy to work

| # | What | Where | Why it blocks a copy |
|---|------|-------|----------------------|
| M1 | Website addresses allowed to call the API (CORS) are Sofien's Vercel URLs and `alphatrade.sofienfejji.com`, written as fixed values | `render.yaml` (`CORS_ORIGINS`, both services) | A friend's website would be refused by their own API. Needs `sync: false` (set in their dashboard). |
| M2 | Demo bot owner pins: organization, user, BloFin account IDs | `GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID` / `_USER_ID` / `_ACCOUNT_ID` in `backend/src/app/core/config.py`; listed in `render.yaml` | The bot only acts for the pinned org. A new copy has new IDs that today must be dug out of the database by hand. |
| M3 | BloFin activity pins | `BLOFIN_ACTIVITY_ORGANIZATION_ID`, `BLOFIN_ACTIVITY_EXPECTED_UID` (`backend/src/app/services/blofin_activity_config.py`, checked in `services/blofin_sync_service.py`) | Sync refuses without them (fails closed, which is good); needs a guided way to set them. |
| M4 | Other single-org / single-user pins | `BLOFIN_LIVE_JOURNAL_ORGANIZATION_ID`, `RISK_POLICY_OWNER_USER_ID`, `PLATFORM_OPERATOR_USER_IDS` (`core/config.py`, `security/rbac.py`), `WATCHER_PAPER_ORGANIZATION_ID`, `TRADINGVIEW_WEBHOOK_ORGANIZATION_ID` | Same as M2: each copy needs its own values, set once at setup. |
| M5 | One Telegram bot and one chat per server | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (`core/config.py`; used in `providers/alert_delivery/telegram.py`, `services/safety_alerts.py`) | Fine for option 1 (each copy creates its own bot), but setup must explain how to get the chat id. |
| M6 | BloFin keys live in server settings, not per user | `BLOFIN_API_*`, `BLOFIN_READONLY_API_*`, `BLOFIN_LIVE_READONLY_API_*` (`core/config.py`) | Fine for option 1; the guide must say exactly which key type (demo, read-only) goes where. |
| M7 | Production Blueprint is a draft with Sofien's service names | `deploy/render.production.draft.yaml`, `render.yaml` (names `alphatrade-*-staging`) | A one-click template needs one clean Blueprint with neutral names and every secret as `sync: false`. |
| M8 | Frontend points at one API | `NEXT_PUBLIC_API_URL` (and `NEXT_PUBLIC_*` flags) in Vercel, `frontend/vercel.json` | Each copy sets its own API address at deploy time. |
| M9 | Support services must exist | `DATABASE_URL`, `REDIS_URL` (required outside local: `RATE_LIMIT_ALLOW_IN_MEMORY_FALLBACK=false`), `QDRANT_URL`/`QDRANT_API_KEY`, `JWT_SECRET`, `OPENAI_API_KEY` | The Blueprint must create or ask for each one. Qdrant (search over knowledge) is the least obvious. |
| M10 | Staging-only flags and paper-first defaults | `ENVIRONMENT`, `EXECUTION_MODE=paper`, `ENABLE_REAL_TRADING=false`, `ACCOUNT_EQUITY_STOP_THRESHOLD_PERCENT=10` (pinned in `render.yaml`); checks in `core/deployment_safety.py` | Keep pinned in the template. Decide whether copies run as `staging` or `production` profile (see open questions). |

### Nice to have (cleanups, not blockers)

| # | What | Where |
|---|------|-------|
| N1 | Sofien's name inside code comments and docstrings (approval notes) | e.g. `services/sfp_forward_test.py`, `services/trading_profile.py`, `strategy_brain/dline/contracts.py` — harmless, can stay as history |
| N2 | Risk profile IDs named after Sofien (`sofien_aggressive_paper` / `_demo`) | `services/risk_policy/profile.py` (line ~543). Rename needs care: the ID is stored, so it is a data change, not just a rename |
| N3 | Prompts speak of "the owner" (good) but describe Sofien's bot setup | `backend/prompts/telegram_conversation.txt`, `telegram_trade_instruction.txt`, `research_idea_draft.txt` — check wording; any change bumps `# version` |
| N4 | Research lab results shown in the app are Sofien's own runs, committed as a static file | `frontend/src/lib/research-lab/research-lab.json` (from `research/lab/`) — fine to ship as "examples", or hide in copies |
| N5 | Knowledge starter pack | `backend/scripts/fixtures/knowledge_seed.json` (via `reingest_knowledge_base.py`) — review for personal content before shipping |
| N6 | One-off owner scripts that must never run on a copy | `backend/scripts/fresh_start_purge.py`, `scripts/*-staging.sh`, `scripts/reset-staging-bootstrap-password.sh` — label them "Sofien's server only". The purge (#710) already refuses any database host other than Sofien's staging Postgres and needs a dated confirm phrase, so it cannot run on a copy as written. A copy that wants a reset needs its own reviewed tool, not this script |
| N7 | Guest demo ("Try the demo") | `GUEST_DEMO_ENABLED` (off by default), `docs/guest_demo.md`. Copies should leave it OFF: it costs AI tokens and is a public door |
| N8 | Demo seed data | `DEMO_SEED_ENABLED=true` in `render.yaml`; `services/demo_seed_service.py`. Copies should start with it off |
| N9 | Hundreds of docs with Sofien's dated evidence, CV/interview docs | `docs/` (e.g. `cv_project_entry.md`, `interview_pitch.md`, `linkedin_project_post.md`) — leave out of a packaged release |
| N10 | Agent process files (Notion reports, iCloud handoff sync) | `AGENTS.md`, `.cursor/rules/70-handoff.mdc`, `80-mobile-sync.mdc` — Sofien's workflow, not the product |
| N11 | LLM tracing (self-hosted Langfuse, #682) | `LANGFUSE_ENABLED` (off by default, `core/config.py`), `deploy/langfuse/`, `docs/observability.md`. The Langfuse stack is a local Docker Compose bound to `127.0.0.1`, and `backend/Dockerfile` does not install the `tracing` extra, so it is not part of a Render copy. Copies leave it OFF; it is not in the cost table |
| N12 | Decision-record judge (#679, #706, #708) | `backend/src/app/decision_judge/`, `evaluation/evaluate_decision_judge.py`, `docs/evaluation.md`. A developer gate (offline replay in `scripts/ci-local.sh`), not used by the running app; the live eval is opt-in and spends AI credit (`JUDGE_MODEL`). Its golden set and replay (`evaluation/datasets/decision_golden_set.json`, `decision_judge_replay.json`) are Sofien's own trade decisions: review before shipping, like N4 and N9 |

Not part of a copy: the nightly research loop (`research/lab/AGENT_LOOP.md`) runs from Claude Code
sessions, not from the app. A copy works without it.

## 2. Setup flow for a new user

### 2a. One-click deploy

1. **Database first.** Recommended: Render Postgres (created by the Blueprint, simplest). Alternative:
   Supabase (move kit exists: `docs/runbooks/database_move_supabase.md`). Paste the address as `DATABASE_URL`.
2. **"Deploy to Render" button** in the README, pointing at a clean `render.yaml`. It creates the API,
   the worker, Redis (Render Key Value) and optionally Postgres. Render asks for each secret as a
   blank field. Migrations run automatically (`preDeployCommand: alembic upgrade head`).
3. **"Deploy with Vercel" button** for `frontend/`, asking for `NEXT_PUBLIC_API_URL`.
4. Paste the Vercel address back into Render as `CORS_ORIGINS` (one step the guide must make obvious).
5. Qdrant: free Qdrant Cloud cluster, or leave knowledge search off at first.

### 2b. First-run owner bootstrap (new screen, replaces hand-copied IDs)

1. First visit shows "Create the owner account" (only while no user exists; locked afterwards).
2. Screen shows a checklist: database ok, Redis ok, AI key present, BloFin demo key present, Telegram present
   (yes/no only, never values).
3. "Link BloFin demo": the server reads the demo account and shows the account UID; the owner confirms.
4. The screen then shows the exact values for the pins (org, user, account, activity UID) with copy
   buttons and "paste these into Render". Later version: store them in the database so no pasting is needed.
5. "Link Telegram": send `/start` to your own bot; the screen shows the chat id to paste in Render.
6. Everything trading-related stays OFF until the owner switches it on, one flag at a time, with the guide.

### 2c. Keys and accounts each user needs (costs are rough estimates, Dec 2026, check current prices)

| Account / key | Needed for | Rough cost / month |
|---|---|---|
| GitHub account (access to the repo) | Deploy buttons read the code | Free |
| Render: API + worker (Starter) | Backend | ~$14 (estimate) |
| Render Key Value (Redis) | Logins, rate limits | ~$0–10 (estimate) |
| Postgres (Render or Supabase) | All data | ~$0–25 (estimate) |
| Vercel | Website | Free (Hobby, non-commercial) or ~$20 Pro (estimate) |
| Qdrant Cloud | Knowledge search | Free tier, ~$0–25 (estimate) |
| OpenAI API key | Agent chat, Telegram, reviews | ~$5–50 depending on use (estimate); built-in warning at $50/day |
| BloFin **demo** API key | Demo bot | Free (demo money) |
| BloFin **read-only** live key (optional) | Real-money journal mirror | Free |
| Telegram bot (BotFather) | Co-pilot | Free |
| Own domain (optional) | Nice address | ~$1–2 (estimate) |
| **Total** | | **~$25–80 / month (estimate)** |

## 3. Safety defaults for copies

- **Real money stays impossible.** Template pins `EXECUTION_MODE=paper`, `ENABLE_REAL_TRADING=false`;
  `core/deployment_safety.py` and `core/exchange_safety.py` refuse otherwise. No setting in the guide turns it on.
- **Real-money key is read-only.** Only the read-only journal mirror uses it; the server checks
  `readOnly=1` each cycle (`services/blofin_live_key_check.py`). The guide says: create it with "Read" only.
- **Demo first, with limits.** Bot flags start OFF; both caps (account cap and bot cap) and the 10%
  daily equity stop are on from day one; leverage writes stay off unless the owner turns them on.
- **Secrets only in the user's own dashboards** (Render, Vercel). Never in chat, email, the repo, or to Sofien.
  The setup screen shows yes/no, never values.
- **Disclaimers:** first-run screen and README: "not financial advice; demo/paper software; you run it at
  your own risk and cost; no guaranteed returns". Wording to be checked by a lawyer.
- Guest demo and demo seed OFF by default on copies.

## 4. Updates

- **Recommended:** Sofien publishes tagged releases (e.g. monthly) on a `release` branch. Each copy is a
  private fork; Render auto-deploys from the user's fork. To update, the user clicks "Sync fork" on GitHub.
- Template repo is worse for updates (no link back); private zip releases are harder for non-technical users.
- **Migrations** run automatically on deploy. Rule for releases: only additive, backward-safe migrations
  (already enforced for destructive ones by `backend/tests/test_migration_safety.py`); a release that needs
  data changes ships with a note and a dry-run step. Main already has such migrations: `c9tgreplay001`
  refuses the upgrade if a Telegram instruction from the last 7 days cannot be tied to exactly one chat, and
  `c10tgmemory001` clears the Telegram chat memory (`docs/telegram_conversation.md`). A new copy starts with
  empty tables and is not affected, but release notes must name any migration like these.
- **Do not break a live demo bot:** release notes list any new flag; new features ship OFF by default;
  the worker finishes its cycle before shutting down (`maxShutdownDelaySeconds: 60` exists); a release
  is tested first on Sofien's own staging for a few days. A "check my setup" page after update shows
  missing settings.
- Keep a short changelog per release in plain words.

## 5. Distribution and licence options

- **Private repo access** (invite each person's GitHub to a read-only copy): easiest now, works with
  "Sync fork". Access can be removed, but they keep what they already copied.
- **Packaged release** (Docker images + Blueprint): hides less than it seems; more work. Later.
- **Licence types to discuss with a lawyer:** proprietary licence (paid, per person, no resale); source-available
  (e.g. "Business Source"-style: free to read, paid to use); open source (free, no control). Proprietary
  or source-available fits "sell a licence".
- **Selling setup** = a fixed fee to do the steps in section 2 with them on a call, plus an optional
  monthly support fee. They still pay their own hosting.
- **Questions for a lawyer (not legal advice):** liability if someone loses money; whether a trading tool
  needs any financial licence in their country; Vercel Hobby non-commercial terms; BloFin and OpenAI terms
  for redistributed apps; data-protection duties (Sofien holds none of their data in option 1, confirm);
  licence wording and refund terms.
- **Keep option 2 possible:** do not hard-code anything new per copy; keep pins as settings that could later
  move into the database per organization; keep every key in settings, never in code.

## 6. Work breakdown

Sizes: S < 1 day, M 1–3 days, L about a week (agent time, rough).

**Milestone 1: one friend runs a copy (guide + Sofien helps)**

1. Make `CORS_ORIGINS` a per-copy setting (`sync: false`) in `render.yaml`; keep Sofien's value in his dashboard. **S**
2. Clean self-host Blueprint `deploy/render.selfhost.yaml` (neutral names, Postgres + Key Value, all secrets blank,
   safety values pinned, guest demo and seed off). **M**
3. "Deploy to Render" / "Deploy with Vercel" buttons + `docs/self_hosting_guide.md` (plain words, screenshots). **M**
4. Small owner script `backend/scripts/print_owner_pins.py`: prints the org / user / account IDs to paste. **S**
5. Telegram "what is my chat id" reply on `/start` when no chat id is set. **S**
6. Review prompts, knowledge seed and research-lab export for personal content (bump prompt versions if changed). **S**

**Milestone 2: setup without help**

7. First-run "Create owner" screen (locked once a user exists) + demo-parity sample. **M**
8. Setup checklist page (yes/no per service, never values). **M**
9. Move the pins from env into the database for the owner org (no pasting). **L** (touches hot files; one PR at a time)
10. "Check my setup" after an update. **S**

**Milestone 3: distribution**

11. `release` branch, version tags, plain-words changelog. **S**
12. Licence file and disclaimer text (after lawyer). **S**
13. Rename `sofien_aggressive_*` risk profiles with a safe data migration. **M**

**What Sofien must do himself**

- Approve this plan; pick licence route; talk to a lawyer.
- Decide who gets repo access and invite them.
- Keep his own Render CORS value when step 1 lands (one dashboard edit, his own action).
- Give the friend's GitHub account access; never receive their keys.

## 7. Open questions for Sofien

1. Should copies run with the "staging" safety profile (like yours) or the "production" one?
2. Private GitHub access per friend first, OK? (Yes / prefer something else)
3. Who is friend #1, and do they have a GitHub account?
4. Should copies include your research-lab results as examples, or hide that page?
5. Telegram co-pilot in milestone 1, or app-only first?
6. Is the read-only real-money journal offered to copies, or your server only?
7. Paid from the start, or free for the first friends?
8. Is it OK to rename the `sofien_aggressive` risk profiles to a neutral name later?
