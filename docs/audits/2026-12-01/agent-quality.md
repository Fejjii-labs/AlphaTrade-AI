# Audit: AI agent, evals, tests and docs

Date: 1 December 2026. Code audited: `main` at `62a82fe`.
Scope: the AI agent (model router, prompts, retrieval, memory, attachments, trading
profile, live bot settings), the tests and CI, and the docs. Read-and-report only.
No production code was changed. No external service was called.

**The evaluation harness (`evaluation/`) was not audited.** See "What I could not check".

## One-page summary

The agent's core safety design is sound. The chat model has no tools. It cannot
place an order or change a setting. Every action is a draft that the user must
confirm through a separate, checked request. Documents and attachments are fenced
off as untrusted text. One user cannot read another user's documents, notes or
attachments. The trading profile is computed in code, with sample sizes. The
configured model defaults match the canonical ones.

The problems are in three places.

**1. The agent can state wrong bot settings as "live".**
The new "Live bot settings" block has three defects. The list of strategies per
coin is always empty for real data, because the lookup compares two different kinds
of id. The values are read from the web service's configuration, while the bot keys
are declared only for the worker, so the agent may report defaults that the bot is
not running. And when the database read fails, the block still says "not set" and
"no coins saved" as if that were the truth.

**2. Facts can be cut off without notice.**
The facts sent to the model are cut at 16,000 characters. The trading profile and
the bot settings are added last, so they are the first to be lost. Nothing tells
the model or the user that a cut happened.

**3. The tests that protect the agent do not run on pull requests.**
Pull-request CI picks tests by file name. For most agent, router, retrieval,
guardrail and prompt files there is no test with a matching name, so a change to
them merges with none of their tests run. Nothing runs on `main` after a merge.
The full suite runs only by hand, and the hosted full job probably cannot pass as
written (not confirmed by a run). The rule "bump the prompt version when the text
changes" is enforced by a test for one prompt out of eleven.

Smaller points: two model calls record no prompt hash, against the stated rule; a
voice turn can save a permanent memory note with no on-screen step; attached
documents are forgotten after one turn; several indexed docs still describe the
agent as it was on 7 October.

Count: 0 critical, 4 high, 9 medium, 8 low.

Local test run: 92 agent-related backend test files, on a private database.
About 1,270 tests passed and 3 failed (counts read from the progress output). Two failures are migration
tests that refuse any database name other than `alphatrade_test` (L-6). The third,
`test_agent_live_integration.py::test_large_saved_note_lookup_reaches_playback`,
timed out on a one-second wait in four runs out of four (L-8).

---

## High

### H-1. The "Live bot settings" block can give wrong values

Three separate defects in one feature.

**a. Strategies per coin are always "none".**
- Where: `backend/src/app/services/live_bot_settings.py:157-166, 199-204`.
- What goes wrong: the block looks up each watchlist `strategy_ids` entry in a map
  keyed by `UserStrategy.id` (a UUID). The watchlist stores strategy type names, not
  UUIDs (`backend/src/app/services/market_service.py:40, 84`;
  `backend/src/app/schemas/market.py:46`). The lookup never matches.
- Why the test passes: `backend/tests/test_live_bot_settings.py:135` seeds a UUID
  string, which the API cannot produce.
- Scenario: the user asks "which strategies run on BTC?". The facts say
  `BTCUSDT: none`. The agent answers that nothing is enabled.
- Likelihood: certain for every watchlist row saved through the API.
- Fix: read the same source the bot uses to decide what it trades, and seed the
  test through the API path. Which source the bot uses today is **UNVERIFIED**
  (`docs/coin_strategy_assignments.md:29` says the bot no longer scans these rows).

**b. The values come from the web service, not the worker.**
- Where: `backend/src/app/services/live_bot_settings.py:7-8, 65-135`;
  `render.yaml:262-288`.
- What goes wrong: the block prints `Settings` of the process that serves chat.
  In `render.yaml` the `GOVERNED_DEMO_*` bot keys are listed only under the worker
  service (line 131 onward). The web service (lines 6-130) does not list them. If
  they are not also set by hand on the web service, the agent prints code defaults:
  SFP off, forward test "not set (SFP entries refused)", partial exits off, no
  ladder families. The header calls this "Live bot settings". Neither the block nor
  the system prompt carries the caveat that is in the module docstring.
- Scenario: SFP is on in the worker. The user asks "is SFP trading?". The agent
  says SFP is off and entries are refused.
- Likelihood: high if the web service lacks the keys. Whether it does is
  **UNVERIFIED** (I did not read the staging environment).
- Fix: declare the same keys on the web service in `render.yaml`, or have the
  worker publish its effective settings to the database and read those. Add one
  line to the block saying where the values come from.

**c. A failed read is shown as real values.**
- Where: `backend/src/app/services/live_bot_settings.py:146-154`.
- What goes wrong: on a database error the block is still built from an empty
  record. It says "Risk per trade: not set saved for the bot (defaults in use)" and
  "no enabled watchlist coins are saved". Only `SQLAlchemyError` is caught; any
  other error fails the whole turn. No test covers this path.
- Likelihood: low, but the answer is then confidently wrong.
- Fix: on failure print "owner settings unavailable this turn" and nothing else
  for those lines.

### H-2. Stored facts are cut at 16,000 characters with no notice

- Where: `backend/src/app/interactive_agent/conversation.py:163`
  (`factual_context[:RECORDED_EVIDENCE_LIMIT]`, limit set at `contracts.py:26`).
  Order of assembly: `service.py:565-569` (uploaded document text), then
  `service.py:618-632` (trading profile, then live bot settings, appended last).
- What goes wrong: knowledge passages (budget about 12,000 characters,
  `knowledge_context.py:18`), saved notes and uploaded document text come first.
  The two small authoritative blocks come last. The cut is a plain slice: it can
  fall mid-line or mid-number, and no "truncated" line is added.
- Scenario: the user asks "what does my playbook say about risk, and what is the
  bot's risk set to?". The playbook fills the budget. The settings block is lost.
  The model answers the second half from the playbook text.
- Likelihood: high on turns with a source document or many knowledge hits;
  moderate on plain chat.
- Fix: put the profile and settings blocks first, give each section its own
  budget, cut on line ends, and add an explicit "facts truncated" line and a UI
  limitation.

### H-3. Pull-request CI does not run the agent's tests

- Where: `scripts/run_backend_focused.py:89-106`; `.github/workflows/ci.yml:3-11`.
- What goes wrong: tests are selected as `tests/test_<changed file stem>*.py`,
  plus two hand-kept maps for SFP and demo safety. Most files under
  `interactive_agent/`, `agents/`, `guardrails/`, `rag/`, and
  `services/model_router.py`, `providers/llm.py` and `backend/prompts/*.txt` have no
  test with a matching name. The workflow triggers are `pull_request` and manual
  dispatch only, so nothing runs on `main` after a merge. Tests that need
  PostgreSQL skip on pull requests.
- Scenario: a pull request edits a prompt body and forgets the version bump, or
  breaks the hash computation in `model_router.py`. CI is green.
  `test_prompt_registry.py` and `test_model_call_prompt_hash.py` never ran.
- Likelihood: high for any agent change that does not also touch its test file.
- Fix: add a directory-to-tests map for the agent (as was done for demo safety),
  including prompts and the lockfile. Add a test that fails when a test file
  imports a mapped module but is not in the map.
- Related, same cause: the demo-safety map added for the previous audit leaves out
  tests written for that audit's other fixes (`test_audit_h3_ladder_stop.py`,
  `test_backup_stop_race.py`, `test_demo_day_realized_pnl.py`,
  `test_blofin_recorded_responses.py`). This part was reported by a reviewer and
  only spot-checked by me.

### H-4. The hosted full backend job probably cannot pass (UNVERIFIED by a run)

- Where: `.github/workflows/ci.yml:153` (`actions/checkout@v4`, default depth 1);
  `backend/tests/test_pr237_migration_aware_rollback.py:548-554`;
  `scripts/ci-local.sh:39-48`.
- What goes wrong: one test archives three historical commits. The local script
  fetches them first. The hosted job does not. With a depth-1 checkout the test
  should fail, the pytest step fails, and the skip-guard step after it never runs.
- Why it matters: this job is the only hosted run of the full suite, mypy and the
  skip guard. If it cannot go green, the only evidence of a full run is the
  self-reported local block in the pull-request body.
- Likelihood: high on static evidence. I did not dispatch the job (not allowed).
- Fix: `fetch-depth: 0` or the same fetch loop as the local script. Dispatch it
  once and record the run.

---

## Medium

### M-1. Two model calls record no prompt hash

- Where: `backend/src/app/interactive_agent/memory.py:73`,
  `backend/src/app/interactive_agent/document_suggestion.py:92`
  (`ModelCallTelemetryService(None)`);
  `backend/src/app/services/model_call_telemetry.py:108-109`.
- What goes wrong: both run from routes with no turn context and no session. The
  telemetry service then returns the attempt with `persisted=False`. No
  `ModelCallAttempt` row, hash, usage or cost is stored. This breaks the stated
  rule that every model call records its prompt hash. Tests check only that the
  request carries a prompt id.
- Likelihood: certain, on every memory proposal and document suggestion.
- Fix: pass a session, and assert a stored row per caller in a test.
- Also outside the record: the realtime and live voice session instructions
  (`agent_voice/protocol.py:67`, `agent_voice/live_protocol.py:26`) do not go
  through the router at all. Reported by a reviewer; not re-read by me.

### M-2. The version-bump rule is enforced for one prompt only

- Where: `backend/tests/test_prompt_registry.py:45-50`.
- What goes wrong: only `interactive_agent_system` has a pinned hash. Seven
  version-1 prompts are compared with saved copies, and that check is skipped once
  a prompt goes above version 1. `agent_memory_proposal` and
  `agent_document_suggestion` have no check. A body edit with no bump passes even
  the full suite.
- Also: text written in Python and sent to the model is outside the version and
  the hash. Examples: the user-message scaffold (`conversation.py:158-164`), the
  profile header, the bot-settings block, the attachment framing. Two recent
  commits added such text with no bump: `5ae2b99` (attachments) and `fae6d13`
  (bot settings). The system prompt, still version 4, never mentions the bot
  settings block, so the model has no rule for how to use it.
- Fix: one manifest of `{prompt id: (version, hash)}` for all prompts. Move
  model-facing rules for each block into the prompt file.
- Sound: in the history I could see, every commit that changed a prompt file body
  did bump the version (`9034749`, `f34b369`).

### M-3. The next prompt bump will break the skip guard

- Where: `backend/tests/test_prompt_registry.py:47-50`; `scripts/ci-skip-guard.sh:15`.
- What goes wrong: a bumped prompt makes its legacy test skip. The one prompt
  already bumped uses the whole allowed baseline of one skip. The second bump gives
  two skips and a red full gate. The easy response is to raise the baseline, which
  then lets one real fixture skip through unnoticed.
- Fix: build the test's parameter list from prompts still at version 1, so the
  baseline can be zero.

### M-4. A voice turn can save a permanent memory note with no confirmation step

- Where: `backend/src/app/agent_voice/service.py:399-404` (the voice model's tool
  argument becomes the turn message); `backend/src/app/interactive_agent/service.py:751-775`
  (`create_confirmed`, source "user command").
- What goes wrong: "remember that ..." saves a confirmed note at once. In voice the
  text is the model's rendering of what it heard, not the user's typed words.
  Confirmed notes are then added to every later conversation as the user's own
  rules. The same pattern also misfires in text: "Remember that BTC trade
  yesterday, how did it go?" becomes a note.
- Scope: this cannot place an order or change a setting. It changes future advice.
- Likelihood: moderate.
- Fix: on voice turns save the note as pending. In text, show a confirm chip.

### M-5. Attached documents are forgotten after one turn

- Where: `backend/src/app/interactive_agent/attachments.py:276-293`;
  `backend/src/app/interactive_agent/conversation_context.py:228-247`.
- What goes wrong: only the current turn's attachments are read. History carries
  the typed text only, with no marker that a file existed.
- Scenario: the user attaches a PDF, gets an answer, then asks "and section 3?".
  The model has no document. It answers from its own earlier reply or guesses.
- Likelihood: high for any follow-up question.
- Fix: re-include a bounded part of the conversation's documents, or at least a
  history line naming the file and saying its text is no longer supplied.

### M-6. Sources shown to the user can include passages the model never saw

- Where: `backend/src/app/interactive_agent/knowledge_context.py:218-248, 333-342`.
- What goes wrong: vector hits only choose documents. Passages are then re-ranked
  by word overlap. Hits that were not sent are still added to the displayed
  sources. Reported by a reviewer; not re-read by me.
- Fix: show only passages that were included, and keep the hit passage itself.

### M-7. Failed or fallback embeddings leave documents unsearchable

- Where: `backend/src/app/rag/indexing.py:417-420, 485-491`;
  `backend/src/app/services/rag_service.py:586-633`.
- What goes wrong: after about 30 seconds of provider failure a job is marked
  failed and is never retried automatically. In the non-strict mode, mock vectors
  are stored and the job is marked ready; later searches withhold them, and the
  retry endpoint refuses ready jobs. There is no bulk reindex. Reported by a
  reviewer; not re-read by me. Which mode staging runs is **UNVERIFIED**.
- Fix: reconcile failed and fallback jobs, and add a reindex command.

### M-8. Model-name drift that the consistency test does not catch

- `AGENT_VOICE_REASONING_MODEL` is not in `.env.example` and not in
  `backend/tests/test_model_defaults_consistency.py:26-32`.
- `docs/staging_deployment_runbook.md:142, 148` tells the operator to set
  `AGENT_VOICE_REASONING_MODEL=gpt-6-luna`. The canonical default is `gpt-6.1-sol`.
  The doc does not say why it differs.
- `docs/agent_workflow.md:42` says voice uses `AGENT_REASONING_MODEL`. It uses the
  voice model.
- The chat turn forces both tiers to `AGENT_REASONING_MODEL`
  (`conversation.py:118-127`); `docs/agent_workflow.md:42` describes it as a Tier A
  call, which suggests `gpt-6.1-sol`.
- Fix: add the sixth key to the test and to `.env.example`; correct the three doc
  lines.

### M-9. Indexed docs describe the agent as of 7 October

`docs/README.md` lists these as "the system as it is today".
- `docs/agent_workflow.md:92` and `docs/current_status.md:138` say the server
  accepts no image bytes. `POST /agent/attachments` accepts images
  (`backend/src/app/api/routes/interactive_agent.py:317-329`), and
  `docs/current_status.md:28` says so too.
- `docs/rag_system.md:10, 14` says the agent route injects no vector retriever.
  `backend/src/app/interactive_agent/turn_runtime.py:316` passes one.
- `docs/agent_workflow.md` does not mention memory notes, attachments or the live
  bot settings block.
- `docs/agent_trading_profile.md` names system prompt "v3". It is version 4.
- Fix: refresh the two agent pages against the code, and drop version numbers
  from prose.

---

## Low

- **L-1. Trading profile SFP ratings are per organization, not per user.**
  `backend/src/app/services/trading_profile.py:406-408`. A second member would see
  the owner's ratings worded as "you rated". Harmless while each organization has
  one user. The header also says outcomes are simulated while the lines count real
  demo trades.
- **L-2. A failed trading-profile read leaves no note.**
  `backend/src/app/interactive_agent/service.py:1345-1353`. The model is not told
  the profile is missing. No test covers it.
- **L-3. Mypy covers 25 safety modules and none of the agent.**
  `backend/pyproject.toml:81-107`. The router, the agent, retrieval, guardrails and
  the main demo trading services are outside it. It never runs on pull requests.
- **L-4. The skip guard counts only skips.** It ignores xfail and a falling pass
  count. The hosted job uses `-rfE` (`.github/workflows/ci.yml:170`), so its log
  cannot name a skipped test, although `docs/ci-local.md` says it can.
- **L-5. The recorded BloFin responses are thin.** Seven read-only replies, no
  order or cancel reply, no error reply, an empty positions list. Two tests assert
  on the fixture's own rows. Reported by a reviewer; not re-read by me.
- **L-6. The test database name is fixed.** `scripts/ci-local.sh:24`,
  `backend/tests/test_execution_account_registration.py:44` and
  `backend/tests/test_paper_stats_mvp.py:40` require `alphatrade_test`. Two agents
  on one machine cannot run the full gate at the same time without two servers.
  `backend/tests/test_knowledge_file_migration.py:45` and
  `backend/tests/test_knowledge_indexing_migration.py:32` also assert the name; both
  failed in my run for that reason alone.
- **L-7. Chunking cuts long paragraphs mid-word.**
  `backend/src/app/rag/text_processing.py:85-95`. Each PDF page becomes one
  paragraph, so most PDF chunks are hard cuts. Page numbers are not stored.
- **L-8. Timing-dependent and dead test code.** Examples reported by a reviewer:
  `backend/tests/test_demo_daily_summary.py:313, 494` (sleep, then assert nothing
  was sent), `backend/tests/test_dashboard_load_perf.py:73` (wall-clock limit),
  `backend/tests/test_dline_live_wiring.py:517-526` (assertions after an early
  return). Not re-read by me. Seen by me:
  `backend/tests/test_agent_live_integration.py:486` waits one second of wall-clock
  time for a voice turn; `test_large_saved_note_lookup_reaches_playback` failed on
  it four times out of four in my container. Whether it also fails on the standard
  database and a normal machine is **UNVERIFIED**; I did not find the cause.

---

## Checked and found sound

- **Advice-only is enforced in code.** The chat model receives messages only, no
  tools (`interactive_agent/conversation.py:150-168`). Actions are chosen by fixed
  rules on the user's message and create drafts only. Confirming is a separate
  request with a content hash and ownership check. The only voice tool is the
  agent turn itself.
- **Prompt hash.** It is computed from the exact system text sent
  (`services/model_router.py:222-223`) and stored on every attempt, failures
  included. All five router call sites pass prompt id and version.
- **Model defaults.** `Settings` matches `CLAUDE.md` for all six models.
  `.env.example` matches for the five keys the test covers. The cost table has a
  row for each default model.
- **Per-user scoping.** Retrieval (vector filter plus SQL re-check), memory notes,
  attachments (read, download, reuse, delete) and bot settings are all scoped to
  the organization and user.
- **Citations.** Labels the model invents are removed and flagged; only passages
  that survived truncation count.
- **Memory.** Notes proposed by the model are stored as pending. Only confirmed
  notes reach the prompt. The block is capped (50 notes, 2,400 characters).
- **Attachments.** Image type is detected from bytes. Size and count limits apply.
  Document text is fenced and cannot close its own fence. Unsent uploads are
  removed after 24 hours.
- **Document suggestion.** Strict output schema; any bad model output falls back
  to the file name. Nothing is saved.
- **Trading profile.** Figures are computed in code on every read. Averages are
  withheld below a sample of 10.
- **Test hygiene.** No xfail. No `assert True`. No skipped frontend unit tests. In
  CI a missing database URL raises instead of skipping. The OpenAI client is tested
  through the real SDK with a mock transport.
- **`docs/ci-local.md`** matches the scripts, apart from the `-rs` point in L-4.

---

## What I could not check

- **The evaluation harness.** The reviewer assigned to `evaluation/` (coverage of
  the new features, the recall and MRR thresholds, trivial passes, datasets) was
  stopped by an automated safety filter before it produced a report. I did not
  redo that work in this session. This whole item is still open and needs a
  separate run.
- **Git history before the last 50 commits.** The checkout is shallow. Prompt
  version history before commit `8b2d1da` was not checked, and not all 62 commits
  since 26 November were visible.
- **Staging.** I did not read the staging environment, so I cannot say which
  values the web service and worker actually run (H-1b, M-7).
- **Hosted CI.** I did not dispatch any workflow (H-4).
- **The full backend suite.** Only the agent subset was run (see the summary).
  The frontend suite was not run.
- **Previous audit fixes.** Only the CI and test fixes were re-checked (H-3, H-4,
  L-4, L-5). The trading-path fixes belong to the other audit areas.
- Items marked "reported by a reviewer; not re-read by me" came from a delegated
  read of the code. They carry file and line references but I did not open each one.
