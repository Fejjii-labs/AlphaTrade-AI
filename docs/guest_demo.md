# Guest demo sandbox ("Try the demo")

A visitor clicks **Try the demo** on the login page and gets a private, throwaway workspace filled
with synthetic data. No email, password or two-factor step. It is deleted after 24 hours.
Off by default (`GUEST_DEMO_ENABLED=false`); turning it on is a deliberate act on staging.

## What a guest gets

- A new organization (`organizations.is_guest_sandbox = true`, `guest_expires_at` = now + TTL) and an
  owner user with no password. Tokens carry a `gst` marker.
- About 100 fictional journal trades over the last 60 days on BTC, ETH, ZEC, TAO and HYPE: bot trades
  for D-line, Nested and SFP (partial take-profits, stop moves, post-trade reviews), manual trades, and a
  sample "Real money" account (including two liquidations and one full-margin loss).
- Three open sample positions for the dashboard's "Open positions" section: a bot long in profit after
  TP1 with its stop moved to entry, a bot short slightly negative, and one hand-placed trade. Their
  current price is made up by `services/dashboard/open_positions.py`; no real price, snapshot or account
  row is read for a guest, and the section is labelled "Sample data · not a real account".
- Strategies with versions and rules (all **disabled**), risk settings with both caps (account cap and
  bot cap), a watchlist, journal notes, lessons, alerts settings (Telegram shown as not connected),
  agent memory notes, a trading profile and Take / Skip ratings, and a short sample playbook in Knowledge.
- Seeding is deterministic (fixed seed, dates relative to now): `services/guest_demo_seed*.py`.
- Knowledge indexing: seeded documents are indexed only with local/mock providers. With real OpenAI and
  Qdrant they are stored un-indexed and no indexing job is queued (so the worker never calls OpenAI for a
  guest). Search over the seeded playbook is therefore empty in production-like config.

Research (read-only, sample data only):
- **Day review** shows a fixed sample day (`services/day_review_sample.py`) on seeded random-walk
  candles; the candle route answers a guest with those candles, never an exchange read.
- **Ideas** shows three made-up sample ideas (`services/research_ideas_sample.py`).
- **Results** lists the real lab runs (public, static) without charts, plus a **Sample run (demo)**
  section: made-up Nested trades on the same sample candles (BTC, ETH, ZEC, TAO, HYPE), replayed with
  the current ladder and with the sample idea "Stop to break-even after TP1"
  (`services/research_results_sample.py`, committed as
  `frontend/public/research-lab/sample/sample-run.json`; regenerate with
  `python -m app.services.research_results_sample --write`). Only this sample run is drawn on sample
  candles; a real run's levels are never drawn on them.

Telegram (sample only): Settings > Alerts shows a guest the sample messages for one made-up trade
(opened, TP1 hit with the stop moved to break-even, TP2 hit, two trailing-stop moves, runner closed,
trade closed), chosen by the live `ladder_update` and written by the live formatters
(`services/guest_demo_telegram_sample.py`, committed as `frontend/src/lib/guest-demo/telegram-samples.json`;
regenerate with `python -m app.services.guest_demo_telegram_sample --write`; a change to the formatters
or `partial_exits/` selects its staleness test in focused CI). Nothing is sent. The Bot
page's "Telegram instructions" sample is separate: it shows messages the owner sends to the bot.

A guest can use the dashboard, Trades, Stats, journal, Strategies (read-only strategy brain), Risk
settings, Knowledge (read-only while the agent is off), alerts (in-app) and Settings (account tabs minus
security).

On the Bot page a guest sees "Open bot trades (sample)": a local simulation of "Close now" and "Close
all bot trades" on two made-up trades (`components/autonomous/OpenBotTradesSimulation.tsx`). It makes
no request; the real list and close routes stay owner-only and are refused for guests server-side.

**The AI agent is off in the demo** (owner decision, 2026-12-03: jailbreak attempts and model cost).
With `GUEST_DEMO_AGENT_ENABLED=false` (the default) the global gate refuses, with 403
`guest_demo_agent_disabled`, every guest write under `/agent`, `/chat`, `/conversations` and
`/knowledge` except a short reviewed list that never calls a model (create a conversation, structured
strategy proposals, memory notes, saved-entry edits, Knowledge document metadata and deletes). So agent
turns, chat, attachments, document suggestions, memory proposals, capture retry, agent proposal
decisions, Knowledge search, ingest, file preview/import and indexing retry are refused before any
dependency, quota check or model call. Reads stay open so the agent page renders. The agent page shows
an "AI agent: off in the demo" notice to guests instead of the message box.

## Guardrails (server-side; the UI only hides things)

| Guardrail | Where |
| --- | --- |
| Global gate: a guest token reaches only `GUEST_ALLOWED_PREFIXES`; everything else is 403 `guest_sandbox_blocked`. New routers are closed by default. | `core/guest_sandbox.py` (`guest_path_blocked`), `security/guest.py` (`guest_sandbox_gate`), wired in `main.py` |
| Agent off: no guest request reaches a model (LLM or embeddings) unless `GUEST_DEMO_AGENT_ENABLED=true`; 403 `guest_demo_agent_disabled`. New agent/chat/Knowledge writes are refused until reviewed. | `core/guest_sandbox.py` (`guest_agent_path_blocked`), `security/guest.py`, `tests/test_guest_demo_agent_off.py` |
| Token marker must match the org row; expired sandboxes sign nobody in; guests cannot log in by password | `services/auth_service.py` (`resolve_tenant`, `login`, `refresh`) |
| Agent off, behind the gate: a guest's journal, note, lesson and strategy edits still store Knowledge documents, but their indexing is recorded as not run (`failed` / `guest_demo_agent_off`) and the indexing worker skips any guest job and never re-queues a guest document, so nothing is embedded. Knowledge search and retry-indexing refuse a guest organization in the service too. | `core/guest_sandbox.py` (`guest_model_calls_off`, `ensure_guest_model_calls_allowed`), `rag/indexing.py`, `services/rag_service.py`, `tests/test_guest_demo_model_calls.py` |
| No exchange: exchange, execution (incl. manual demo preview/confirm), BloFin activity, worker, organizations, Telegram routers refuse guests a second time | router `dependencies=[Depends(forbid_guest_sandbox)]` |
| No exchange in services: demo-account org check (audit M-1), sync, manual mirror (also the live read-only journal), manual demo scope, venue dispatch | `core/exchange_demo_access.py`, `services/blofin_sync_service.py`, `services/blofin_demo_manual_mirror.py`, `services/manual_demo_service.py`, `services/venue_submit_dispatcher.py` |
| Worker never scans a guest org | `workers/watcher_paper.py`, `workers/watcher_paper_targets.py`, `services/paper_exit_monitor.py` (open-trade scan), `services/risk_policy/equity_stop.py` (equity stop sweep and its orphan-row page) |
| Sample data stays out of shared numbers: the indexing queue counts behind the worker's `degraded` status, and the open-row checks of the database move and the fresh-start purge (sandbox rows are printed on their own line) | `rag/indexing.py` (`queue_counts`), `operations/db_move.py`, `scripts/fresh_start_purge.py` |
| No Telegram: enrollment route and runtime refuse guests | `api/routes/telegram_enrollment.py`, `telegram_activation/runtime.py` |
| AI cost cap: per-sandbox quota (messages, tokens, cost) with a "Demo limit reached" message | `services/guest_demo_service.py` (`_quota`), `services/quota_service.py` |
| Rate limits per guest: chat/turns, knowledge search, uploads; size and count caps | `security/guest.py`, `services/turn_policy.py`, `api/routes/knowledge.py`, `interactive_agent.py`, `journal.py` |
| Isolation: every route is tenant-scoped; tests prove a guest sees neither Sofien's org nor another guest | `tests/test_guest_demo.py` |
| Abuse limits: per-IP creations per hour, cap on live sandboxes | `security/rate_limit.py`, `services/guest_demo_service.py` |
| Cleanup: rows, Qdrant vectors, then org and users; never touches a non-guest org | `workers/guest_demo_cleanup.py`, `services/guest_demo_service.py` |

Known limit: the fresh-start purge prints whole-table row counts, which include sandbox
rows; it prints the number of sandboxes next to them. Database size (storage alert) also
includes sandbox rows until cleanup deletes them.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `GUEST_DEMO_ENABLED` | `false` | Master switch; also shows the login button |
| `GUEST_DEMO_AGENT_ENABLED` | `false` | AI agent inside the sandbox (turns, chat, Knowledge search and uploads). The UI shows the agent as off for every guest. |
| `GUEST_DEMO_TTL_HOURS` | 24 | Sandbox lifetime |
| `GUEST_DEMO_MAX_LIVE_SANDBOXES` | 50 | Cap on live sandboxes (friendly "demo is full" 503) |
| `GUEST_DEMO_CREATIONS_PER_IP_PER_HOUR` | 3 | Sandbox creations per client IP |
| `GUEST_DEMO_DAILY_MESSAGE_LIMIT` | 30 | Agent messages per sandbox |
| `GUEST_DEMO_DAILY_TOKEN_CAP` | 60000 | Model tokens per sandbox |
| `GUEST_DEMO_CHAT_PER_MINUTE` / `_SEARCH_PER_MINUTE` / `_UPLOAD_PER_HOUR` | 6 / 10 / 6 | Per-sandbox rate limits |
| `GUEST_DEMO_UPLOAD_MAX_BYTES` / `_UPLOAD_MAX_COUNT` | 262144 / 3 | Upload caps |

## Turn it on or off

On: set `GUEST_DEMO_ENABLED=true` on the API (and the worker, which runs the cleanup every 10 minutes),
then redeploy. The migration `b7guestdemo001` must be applied first. Off: set it to `false`; the login
button disappears and creation returns 404. Existing sandboxes still expire; run
`python -m app.workers.guest_demo_cleanup` (with the flag on) to purge them, or delete rows with
`is_guest_sandbox = true`.

## Deleting protected history (resolved)

PostgreSQL triggers forbid DELETE on strategy versions, lifecycle events and journal history. Cleanup
used to bypass them with `SET LOCAL session_replication_role = replica`, which a hosted database role may
not run; it failed with `guest_demo_cleanup_failed {"error": "ProgrammingError"}` on every pass and
expired sandboxes piled up.

Migration `c2guestcleanup001` fixes this without any role grant. The trigger functions now let a DELETE
through only when the row belongs to an organization with `organizations.is_guest_sandbox IS TRUE`
(`app.db.guest_sandbox_delete_guard`). Every other organization stays fully protected, UPDATE is still
refused everywhere, and a row whose organization cannot be resolved is refused. The flag cannot change
after the organization is inserted, and `user_strategies` and `execution_receipts` (the parents the guard resolves an organization through) refuse an `organization_id` change to or from a sandbox, so a real organization can never become deletable. The guard functions pin `search_path`, schema-qualify their lookups, and the trigger functions call the helper by its schema-qualified name, so a temporary table cannot shadow `organizations`. Cleanup no longer
sets `session_replication_role`, the signup path frees at most one expired sandbox in its own savepoint, and the worker deletes each sandbox in its own transaction, so one failure
leaves only that sandbox for the next pass (the cycle reports `failed`). A new DELETE-refusing trigger on
a table cleanup deletes from must be added to `GUARDED_TRIGGER_FUNCTIONS` in a new migration; a test
fails otherwise. Downgrade restores the original strict functions.

## Not covered

The frontend hides controls for guests, but the API is the control. Playwright smoke test:
`frontend/e2e/guest-demo.spec.ts` (`playwright.guest-demo.config.ts`).
