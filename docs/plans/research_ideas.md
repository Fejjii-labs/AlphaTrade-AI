# Plan: Research section, phase 2 — "Ideas"

Branch `claude/research-ideas`. Written before the code, as `AGENTS.md` asks.

**Request.** Sofien approved phase 2 on 4 Dec 2026: the **Ideas** tab of Research
(`/research?tab=ideas`, a "coming soon" note since phase 1, PR #628). The owner describes a rule
change in plain words, the app drafts a precise, testable version, the owner edits and confirms
it, and the nightly lab loop tests it on the bot's own history. Phase 1 plan:
`docs/plans/research_day_review.md`.

**Deviations from `AGENTS.md`, to review with the diff.**
- The task named this file `docs/plans/research_ideas.md` (not `YYYY-MM-DD-<topic>.md`) and asked
  for one implementation PR after the plan commit, with the owner's approval of 4 Dec; no separate
  draft plan PR is opened and the Griller plan gate has not run. The PR is larger than ~400 lines
  (one feature: table, API, model draft, export, lab hand-off, page); it is not merged or deployed
  by the agent.
- PR #601 (`claude/live-balance-card`) also carries a migration, so this PR makes two open
  migration PRs. Whichever merges second re-points its `down_revision` to the new head (neither
  touches data).

## Why
Day review lets the owner judge single setups ("Good call" / "Bot was wrong"). Phase 2 turns such a
judgement into a test: one change with fixed numbers, written down before it is run, scored by the
existing lab against the current live rules. The lab already has the machinery (pre-registered
candidates, dev set, locked holdout, leaderboard); what is missing is a way for the owner to put
his own ideas into the nightly queue and to see what became of them.

## What the owner sees (Ideas tab)
1. **Propose an idea** (form): "What should change?" in plain words (<= 1,000 chars); strategy
   family (Nested / D-line / SFP / all); coins (any of the watchlist, or all); timeframe
   (optional: 15m / 30m / 1h / 4h); Day review setups as examples (optional, at most 5).
   Day review's **Turn into an idea** button (disabled in phase 1) opens this form prefilled with
   that setup: coin, timeframe, family, the setup's day and key, and a one-line description.
2. **Precise draft.** On submit the backend asks the model for a precise, testable version:
   a short title, the one change with fixed numbers, which trades it applies to, what it is
   compared against (the current live rules), and whether the lab can already express it or needs
   a small harness extension (with one sentence on how). If the model call fails or its answer is
   unusable, the idea stays a draft marked **draft needs writing**, and the owner writes the
   precise rule by hand (or presses "Try drafting again"). The owner can edit every field of the
   draft. **Confirm for tonight** is the only way into the queue; nothing is queued without it.
3. **Queue and history.** One card per idea with its status:
   - Draft (or "Draft needs writing");
   - Confirmed, waiting for tonight's run (or "waiting for a later night", with its place in line);
   - Tested: passed dev / failed dev / passed holdout / failed holdout / could not be expressed;
   - Withdrawn.
   Each card shows the owner's original words, the confirmed precise rule, the dates (proposed,
   confirmed, withdrawn), comments, and once tested the numbers (change in R per trade with its
   95% interval, losers saved / winners broken, periods better) with a link to its row in Results.
   The owner can **withdraw** an idea before it runs and **add a comment** at any time.
   Passed ideas show a disabled "Ask to apply to the bot" button with a "coming later" note
   (phase 3; nothing is built for it).
4. **Limits.** At most **5** confirmed ideas a night, in confirmation order; the rest wait for the
   next night, in order. Owner only (`OwnerDep`), tenant-scoped.

## Data flow (the loop never touches the database)
```
owner ── form ──> API ── ModelRouter (prompt research_idea_draft) ──> draft (editable)
owner ── Confirm for tonight ──> research_ideas.status = confirmed (+ SHA-256 of what was confirmed)
nightly trigger session (staging) ── backend/scripts/export_confirmed_ideas.py ──> JSON (<= 5 ideas)
                                     └─ passes the JSON to the lab loop (research/lab/AGENT_LOOP.md)
lab loop ── candidates/<id>.json + idea_links.json (candidate id -> idea id)
         └─ cannot express it -> JOURNAL.md + idea_outcomes.json (append-only)
lab loop ── run.py (dev, holdout if dev passed) ── export_web.py ──> research-lab.json (+ ideaId,
                                                                     + ideaOutcomes) ── merged PR
web app ── Ideas tab reads research-lab.json, matches results by idea id ──> derived status
```
- **Status is derived**, never written back by the loop: a confirmed idea with a matching row in
  `research-lab.json` shows that result (holdout over dev; "could not be expressed" from
  `ideaOutcomes`); a confirmed idea without one shows "waiting". The API stores only draft /
  confirmed / withdrawn.
- **Why a side file for the link.** `research/lab/schema.py` rejects unknown candidate keys
  (`TOP`, "Unknown keys are errors"), so a candidate file cannot carry `"idea_id"` without editing
  the schema (not allowed). The link lives in `research/lab/idea_links.json`
  (`{"<candidate id>": "<idea uuid>"}`); candidate hashes are unchanged.
- **Export.** `backend/scripts/export_confirmed_ideas.py` (read-only; on Postgres the transaction
  is `READ ONLY`) prints JSON of the ideas waiting for tonight for one organization (default
  `GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID`, never a guest sandbox): id, title, the precise rule,
  the owner's words, family, coins, timeframe, example setups, confirmed time, the SHA-256 of the
  confirmed content, and its place in line. It reads the repo's `research-lab.json` (path
  overridable) so an idea that already has a result (a run or a "could not be expressed"
  outcome) is not exported again; the loop itself skips an idea already linked in
  `idea_links.json`. It prints no connection details or secrets.
  Command for the nightly session (from `backend/`, with staging's `DATABASE_URL`):
  `uv run python scripts/export_confirmed_ideas.py > /tmp/owner_ideas.json`
- **The API cannot see lab results** (they live in the repo, not in the database or the backend
  image). The page hides Withdraw once a result is shown; a confirmed idea withdrawn after the loop
  ran but before its result is merged still shows its result, labelled withdrawn.

## Table (additive migration `c0ideas001`, after `b9dayreview001`; no drops)
`research_ideas` (one row per idea; `organization_id` FK cascade, `user_id` FK cascade):
`text` (owner's words), `family` (`nested` / `dline` / `sfp` / `all`), `coins` (JSON list, empty
= all), `timeframe` (nullable), `examples` (JSON list of `{day, setup_key, symbol, timeframe,
family, description}`), `status` (`draft` / `confirmed` / `withdrawn`), `rule` (JSON `{title,
change, applies_to, compared_with, lab_fit, lab_note}`, nullable = needs writing), `rule_source`
(`model` / `owner`), `draft_prompt_id`, `draft_prompt_version`, `draft_model`, `drafted_at`,
`confirmed_at`, `confirmed_sha256`, `withdrawn_at`, `comments` (JSON list of `{text,
created_at}`), timestamps. Index `(organization_id, status, confirmed_at)`.
`scripts/fresh_start_purge.py` keeps it (owner research data, like the Day review feedback).

## API (`/research/ideas`, `OwnerDep`, tenant-scoped)
- `GET /research/ideas` — the ideas (newest first), the watchlist coins, the nightly limit (5).
- `POST /research/ideas` — create and draft (one model call).
- `POST /research/ideas/{id}/draft` — draft again (draft status only; one model call).
- `PATCH /research/ideas/{id}` — edit the owner's fields or the precise rule (draft only).
- `POST /research/ideas/{id}/confirm` — needs a complete rule; stores `confirmed_at` and the
  SHA-256 of the confirmed content. A confirmed idea can no longer be edited.
- `POST /research/ideas/{id}/withdraw` — draft or confirmed.
- `POST /research/ideas/{id}/comments` — add a comment (<= 500 chars, at most 50 per idea).
Nothing here places, changes or cancels an order, changes a bot setting, calls BloFin or sends a
Telegram message. Wrong state -> 409; another organization's idea -> 404.

## Prompt and model call
- New prompt file `backend/prompts/research_idea_draft.txt` with the `# prompt-id:` /
  `# version: 1` / `---` header, loaded through `app/core/prompt_registry.py`; its id and version
  go on `ModelTaskRequest`, and `ModelRouter` records the SHA-256 of the exact system text on
  `ModelCallAttempt.system_prompt_sha256` (CLAUDE.md "Prompt provenance"). The prompt manifest
  (`tests/fixtures/prompt_manifest.json`) and the registry test list are extended.
- Router: `ModelRouter.from_settings` (no hard-coded model name; the Tier A model is
  `LLM_TIER_A_MODEL` from `Settings`), purpose `strategy_review`, user-bound scope (organization,
  user, idea id), temperature 0, strict JSON response format; the reply is validated with the
  Pydantic model. Any failure (provider down, timeout, fallback without content, invalid JSON,
  a secret-looking text refused by the router) leaves the idea as "draft needs writing".
- The prompt states the lab's vocabulary (the candidate fields in `research/lab/README.md`), the
  baseline (current live rules) and the trade sets (Nested 15m/30m/1h and D-line 1h on BTC, ETH,
  ZEC, TAO, HYPE; no SFP trades), so it can say whether the lab can express the idea. The owner's
  words are fenced as untrusted text; the prompt forbids live trading, order or settings advice and
  any claim of profitability.

## Guest demo sandboxes (view-only)
`/research/ideas` is added to the guest allowlist; every write under `/research` is already
refused by the guest gate (`POST/PUT/PATCH/DELETE ^/research`), and every write route also
refuses by the DB-backed tenant flag (`ensure_not_guest`) before any model call. A guest's `GET`
returns 3 seeded sample ideas built in code (fixed ids and dates: a draft, a confirmed idea
waiting for its run, a withdrawn idea; no real data). No sample matches a real lab row, so no
sample shows a tested result. Guests never trigger an LLM
call (tested with a provider that fails the test if called).

## Lab hand-off (research/lab)
- `AGENT_LOOP.md`: new section **Owner ideas**: owner-confirmed ideas come first and count toward
  the nightly maximum; each is pre-registered exactly as confirmed; its link goes in
  `idea_links.json`; an idea the lab cannot express goes in `JOURNAL.md` and in
  `idea_outcomes.json` (append-only) as "could not be expressed"; never re-run an idea already
  linked. Commit list extended with the two files.
- `export_web.py`: every run gets `ideaId` (from `idea_links.json`, else null); the top level gets
  `ideaOutcomes` (from `idea_outcomes.json`). Both files are validated (UUIDs, known outcome) and
  read deterministically; missing files read as empty. `research-lab.json` regenerated; the
  staleness test stays green.
- No change to `run.py`, `replay.py`, `schema.py`, `stats.py`, `store.py`, `config.json`, the trade
  sets or existing leaderboard rows.

## Test plan
Backend: create + model draft (mocked LLM; prompt id/version/SHA on the recorded attempt; no model
name hard-coded); model failure / invalid JSON -> "needs writing", hand-written rule; edit (draft
only); confirm (needs a complete rule; SHA-256 stored; edit after confirm refused); withdraw (draft
and confirmed; not twice); comments; the 5-per-night order (6 confirmed -> 5 exported, the 6th
next, in confirmation order; withdrawn and tested ideas skipped); the export script (JSON shape,
organization default, guest org refused, missing lab file); derived status from a fixture
`research-lab.json` (waiting / passed dev / failed dev / passed holdout / failed holdout / could not
be expressed / withdrawn); owner-only (trader refused) and tenant scoping (another org's idea 404);
guest sample, refused writes (gate and route) and no model call; migration safety; prompt registry
and manifest.
Frontend: form (validation, submit, coins/family/timeframe), prefill from Day review (query
string), cards and statuses (each derived status, result numbers and Results link, withdraw and
comment, needs writing, edit + confirm), guest read-only, empty / loading / error states.
Research: `export_web` adds `ideaId` and `ideaOutcomes`, validates the side files, stays
deterministic.
Gate: `scripts/ci-local.sh` against `alphatrade_test_audit`, plus `pytest research/lab/tests`.

## Changes after the independent review of PR #630 (4 Dec)
- **Atomic state changes (B1).** Edit, confirm, withdraw, comment, "draft again" and applying a
  model draft each load the row `FOR UPDATE` (fresh read) and re-check its status in that
  transaction. A `revision` counter is bumped by every change to the words, scope, rule or
  status. Two-session PostgreSQL tests (`tests/test_research_ideas_postgres.py`) cover edit vs
  confirm, withdraw vs confirm and a late draft vs confirm.
- **Asynchronous drafting (M1).** Create and "draft again" answer at once with the idea marked
  *drafting* (`draft_state`, `draft_token`, `draft_started_at`); the model call runs after the
  response (FastAPI background task) with no transaction open, then the result is applied under a
  fresh lock only if the idea is still a draft at the same revision and the draft is still the
  latest one requested (else it is discarded and logged). The page refreshes every 4 s while a
  draft is in progress. Confirm and "draft again" wait while one is in progress; a draft older
  than 5 minutes reads as *interrupted* (the worker never reported back) and no longer blocks.
- **Export integrity (B1, L1).** The export skips any row with `withdrawn_at` set and any row
  whose content no longer hashes to `confirmed_sha256` (logged, counted as
  `skipped_changed_after_confirm`); each idea carries `confirmed_payload` and the hash recipe.
  Database errors print a generic message with the error class only (L3).
- **Daily cap (L4).** At most 30 model drafts per organization a UTC day (create + draft again),
  counted in `research_idea_draft_requests`; over the cap the idea stays *draft needs writing*
  with a message saying why. No model call is made.
- **Lab hand-off (M2, M3).** `AGENT_LOOP.md` "Owner ideas": check each idea's hash; fetch the
  `claude/research-loop-*` and `claude/lab-*` branches and skip ideas already linked there; an
  idea whose rule matches a candidate hash already on the leaderboard is linked to that candidate
  (`idea_links.json` values may be a list), not re-run; `N` = min(5, max(3, owner ideas)), owner
  ideas first. Runs in `research-lab.json` carry `ideaIds` (a list) instead of `ideaId`.
- **Prefill (L8).** After the idea is saved, the Day review prefill is dropped from the URL.
- The migration `c0ideas001` (unmerged, never applied to a shared database) was amended in a new
  commit rather than adding a second revision: five columns on `research_ideas` and the table
  `research_idea_draft_requests`; still additive only.
- L6 / L7: unchanged, as documented above.

## Polish and apply requests, 4 Dec

Branch `claude/research-polish`. Sofien asked on 4 Dec to fix everything outstanding from the
independent review of PR #630 and from Day review (PR #628), and to build the "Ask to apply to
the bot" request (phase 3, the request only). `ResearchLab.tsx` and `research/lab/export_web.py`
are not touched (another agent is working on the Results tab).

**Ideas tab.**
1. *Stale confirm.* Every idea carries its `revision`; `POST /research/ideas/{id}/confirm` takes
   `{"revision": n}` (required) and refuses with 409 when the locked row's revision differs (for
   example a draft landed from another tab). The card reloads the list and says why.
2. *Redraft failure on an idea with a rule.* The reason (unavailable / interrupted / daily limit /
   discarded) shows on the card, above the unchanged rule, not only in the "needs writing" box.
   Saving a rule by hand clears the old reason.
3. *Polling.* A failed refresh keeps the last list and any open editor, shows "couldn't refresh,
   retrying", and polls again with backoff (4 s doubling, at most 60 s).
4. *Withdraw during a draft.* Withdrawing ends the draft state (the late result is dropped by its
   token), and only a draft can read as "drafting".
5. *Withdrawing tested ideas.* The API cannot see the lab export (it lives in the repo, not in the
   backend image or the database), so a server-side check on lab results would be blind. The
   robust option is a database fact: `research_ideas.exported_at`, stamped the first time the
   nightly export hands the idea to the loop (`mark_exported`, a short write transaction after
   the read-only export; `--dry-run` skips it). Withdraw is refused once it is set: an idea can
   only get a lab result after it was exported, so this covers every tested idea and also one
   whose result is still on an unmerged branch. Trade-off: an idea exported to a run that never
   reported cannot be withdrawn any more; it is exported and tested again. Ideas exported before
   this change have no stamp; the page still hides Withdraw once a result is shown.
6. *Queue order.* Confirmation times are compared as dates (milliseconds), not as strings.
7. *AGENT_LOOP.md.* `git fetch` of this repository's branches is the one allowed network use. An
   idea linked only on a branch whose last commit is more than 3 days old and that never reached
   `main` does not block it: the loop treats it as not run, tests it again and names the earlier
   branch in `JOURNAL.md`.
8. *Draft cap.* The count-then-insert of the 30-a-day cap runs under a transaction-scoped
   PostgreSQL advisory lock per organization (`pg_advisory_xact_lock`), so parallel requests
   queue instead of overshooting. SQLite (tests) serializes writes anyway.

**Day review.**
9. *Concurrent feedback.* The verdict is saved with one `INSERT ... ON CONFLICT (organization_id,
   setup_key) DO UPDATE`, so two concurrent first saves never hit the unique constraint.
10. *Clear verdict.* SetupPanel gets a "Clear verdict" control on the existing DELETE route.
11. *Truncated days.* The setup query reads one row past the 4,000-row cap; the stored summary
    records `truncated` and `setup_row_limit`, and the page shows "showing the first N setups".

**Ask to apply to the bot (phase 3, the request only).**
- New additive table `research_idea_apply_requests` (migration `c1applyreq001` after
  `c0ideas001`; also adds the nullable `research_ideas.exported_at`): idea id, the idea's
  `confirmed_sha256`, the result it is based on (run key, passed dev / holdout, the numbers), the
  owner's optional note (<= 500 chars), status `open` / `done` / `declined`, who resolved it,
  timestamps. A partial unique index allows at most one open request per idea; the service also
  checks it under the idea's row lock.
- `POST /research/ideas/{id}/apply-requests` (owner only, guest refused by the gate and by the
  route): the idea must be confirmed, not withdrawn, and the hash sent must equal its confirmed
  hash. `POST /research/ideas/{id}/apply-requests/{request_id}/resolve` with `done` or
  `declined`, owner only, open requests only. Ideas in `GET /research/ideas` carry their requests.
- The card on a passed idea: "Ask to apply to the bot" with an optional note; once sent, "Request
  sent: Claude will prepare the change; nothing goes live until you confirm it.", with "Mark done"
  and "Decline". The API cannot see the lab export, so the result is sent by the page; the export
  checks it against `research-lab.json` when given one (`result_check`).
- Read-only export: `app.services.research_apply_requests.export_apply_requests(session,
  organization_id)` (import-safe: no settings, network or side effects at import; the worker
  image has no `scripts/`), plus `backend/scripts/export_apply_requests.py` next to the
  confirmed-ideas export. The scheduled morning check picks the open requests up from there.
- Nothing in this feature changes a bot setting, an env value, a strategy or an order. It only
  records the request; preparing the change is a separate, owner-confirmed pull request.
- Guests: the 3 sample ideas stay read-only (none passed, so no apply button), and the guest gate
  refuses every write under `/research`.

**Tests.** Backend: Postgres two-session races for the stale confirm, the cap lock and the
feedback upsert; apply requests (owner only, guest refused, one open per idea, resolve), the
export function and script; withdraw refused after export. Frontend: polling keeps data, the
redraft reason, apply button states, Clear verdict, the truncation notice.
