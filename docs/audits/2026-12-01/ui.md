# Product and UI audit, 1 December 2026

Scope: every page of the web app and the figures it shows. Main at `62a82fe7`.
Read-and-report only. No production code was changed and no external service was called.

## One-page summary

The app builds cleanly and its own checks pass. The pages load, handle empty and error
states in most places, and the dashboard maths is sound. The problems are about the app
telling one consistent, complete story.

**The same result shows different numbers on two pages.** The Dashboard and the Stats tab
on Trades each compute win rate and net P&L with their own rules. On a small test set the
Dashboard showed the bot at 6 trades, 50% win rate and +105. The Stats tab showed the same
bot at 8 trades, 80% win rate and +1,105. The Stats tab counts cancelled orders as trades,
mixes simulator trades into the bot's BloFin results, and trusts a stored win/loss label
over the actual profit or loss.

**Trading limits cannot be seen or changed anywhere.** The cards for the daily loss limit,
trades per day, risk per trade and the bot's own caps still exist in the code, but no page
shows them. Old links to the risk page land on the Bot page at an anchor that is not
there. The limits still apply on the server.

**Two features look half-removed.** After the Strategy options panel was removed, the chat
no longer appears able to start a new strategy, although "New strategy" still leads there.
I read this in the code but did not confirm it by running a real model. The monthly
Telegram review tells the user to accept or reject lessons in a Lessons section that no
longer exists.

**Chat attachments can stop working for good.** Files that are attached but never sent stay
on the server and count against a 40 MB allowance. Nothing cleans them up and the user
cannot remove them. Once the allowance is full, every upload fails with "Couldn't read the
file. Try again."

**Several screens say the wrong thing.** A setup page says "no execution is authorized" for
strategies the bot trades. An SFP rule shows "200%" for a value that is 2 points. The Bot
page can show "On" while trading is paused. Pressing Enter in the "Save to Knowledge" title
box sends the chat message instead of saving.

**Smaller issues:** silent row limits on long lists, one phone layout bug on Trades, raw
internal values on a few screens, and a large amount of unused frontend code.

### Count by severity

| Severity | Count |
| --- | --- |
| Critical | 0 |
| High | 4 |
| Medium | 13 |
| Low | 10 |

### How this audit was done

- Read the frontend (`frontend/src`) and the backend code behind each page.
- Ran `npm run lint`, `npm run typecheck`, `npm run test` (153 files, 1,340 tests) and
  `npm run api:check`. All passed.
- Ran the app locally against a private PostgreSQL database (`alphatrade_test_audit_ui`)
  with the demo seed plus ten synthetic trades, in mock mode. Clicked through every page
  with Playwright at 1366 px and 375 px.
- Findings marked **measured** were seen in the running app. All others were read in the
  code. Anything not confirmed is marked **UNVERIFIED**.

---

## High

### H-1. The Dashboard and Trades → Stats disagree on the same trades (measured)

- **Where:**
  - Dashboard: `backend/src/app/services/journal_performance_dashboard_service.py:320-327`
    (`classify`, by P&L sign), `:339-352` (`is_unfilled_order`), `:113-116` (bot trades
    only when on BloFin demo).
  - Stats: `backend/src/app/services/journal_statistics_service.py:616-626`
    (`_decide_result`, stored label first), `:952-970`;
    `backend/src/app/repositories/journal_trades.py:436-462` (no venue filter, no
    cancelled-order filter).
  - Frontend: `frontend/src/components/journal/TradeStats.tsx:171-183` (source "Bot" is
    `paper_execution` with no venue).
- **What can go wrong:** three rules differ.
  1. Stats counts a cancelled or unfilled order that reached "closed" as a trade. The
     Dashboard drops it.
  2. Stats "Bot" includes internal simulator trades. The Dashboard "Bot" is BloFin demo
     only.
  3. When the stored label and the P&L disagree, Stats believes the label and the
     Dashboard believes the P&L.
  Stats also covers all time while the Dashboard defaults to 90 days, with no date shown
  on Stats.
- **Scenario (measured):** six bot trades on BloFin demo, one cancelled order, one
  simulator trade of +1,000.

  | Page | Trades | Win rate | Net P&L | Profit factor |
  | --- | --- | --- | --- | --- |
  | Dashboard, Demo, Bot, All | 6 | 50.0% | +105.00 | 3.33 |
  | Trades → Stats, Bot | 8 | 80.0% | +1,105.00 | 25.56 |

  Screenshots: `ui/dashboard-demo-all.png`, `ui/trades-stats-bot.png`.
- **Likelihood:** certain for any account with simulator history or a cancelled order.
  Label conflicts are rare.
- **Suggested fix:** make Stats use the Dashboard's row selection and classifier (one
  shared function), scope "Bot" to BloFin demo, and show the period on the Stats tab.

### H-2. Trading limits cannot be seen or changed, and `/risk` lands on a missing anchor

- **Where:** `frontend/src/app/(app)/autonomous/page.tsx:15-30` (mounts only
  `MyBloFinTrades` and `BotSettings`);
  `frontend/src/components/autonomous/BotSettings.tsx:63-64` ("Risk caps still apply on
  the server; they are not shown here");
  `frontend/src/lib/navigation/phase-b-redirects.ts:36-37` and
  `frontend/src/app/(app)/strategies/page.tsx:70` (both send to `/autonomous#limits`);
  `frontend/src/components/autonomous/TradingLimitsCard.tsx:270` (the only `id="limits"`,
  imported by no page).
- **What can go wrong:** `TradingLimitsCard`, `GuardrailsCard`, `RiskProfileSections`,
  `GradeRiskCard`, `LeverageSection` and `LeverageSettingsSlot` are not mounted. The
  account daily loss limit, trades per day, risk per trade, the day timezone and the bot's
  own caps have no screen. The product rule "keep both trade caps and label them" is met in
  the unmounted card only.
- **Scenario:** the bot skips a setup because a daily limit was reached. The user opens an
  old `/risk` link, lands at the top of the Bot page and finds no limit to read or raise.
- **Likelihood:** certain.
- **Suggested fix:** mount the limits card on the Bot page (read-only is enough to start),
  or remove the `#limits` targets and say where limits are set.

### H-3. A new strategy can no longer be started from the app (UNVERIFIED at runtime)

- **Where:** `frontend/src/components/agent/AgentWorkspace.tsx:447-452` (the turn body no
  longer carries an `action`); `backend/src/app/interactive_agent/turn_runtime.py:324`
  (`ordinary_capture=True`); `backend/src/app/interactive_agent/service.py:226-247`
  (a routed `strategy.create` without an explicit action is discarded);
  `frontend/src/app/(app)/strategies/page.tsx:78` ("New strategy" →
  `/agent?intent=strategy`).
- **What can go wrong:** the removed Strategy options panel was what sent the explicit
  action. Without it, a strategy description in chat is treated as an ordinary message.
  The review card with "Confirm and save strategy version", "Compile" and "Approve"
  (`frontend/src/components/agent/StrategyDraftReview.tsx`) would never appear for a new
  conversation.
- **Scenario:** the user clicks "New strategy", describes a setup, and gets a reply or a
  saved note, but no strategy to confirm.
- **Likelihood:** likely, from the code. I did not run it with a real model, so a path
  through the model's own tool choice may exist that I did not find.
- **Suggested fix:** when the page is opened with `intent=strategy`, send the
  `strategy.create` action with the first message; add a browser test that creates a
  strategy through the chat.

### H-4. Abandoned chat uploads fill a quota that the user cannot clear

- **Where:** `frontend/src/components/agent/AgentWorkspace.tsx:238` and `:728`
  (`setPendingFiles([])` with no delete), `:559-563` (every failure becomes one generic,
  retryable message); `backend/src/app/interactive_agent/attachments.py:88-99` (quota on
  unsent files), `:181-190` (delete only on request). `AgentChatAttachment` is used
  nowhere else in the backend, so no clean-up job exists.
- **What can go wrong:** a file that is attached and then left (new conversation, another
  conversation, another tab, reload) stays on the server as "unsent". When the total
  passes 40 MB the server refuses new uploads. The UI hides the server's message and
  offers Retry, which cannot work.
- **Scenario:** over some weeks the user attaches 5 MB screenshots and navigates away
  eight times. From then on every attachment fails with "Couldn't read the file. Try
  again."
- **Likelihood:** medium per session, but it accumulates and does not recover.
- **Suggested fix:** delete ready uploads whenever the tray is cleared without sending;
  add a server sweep for unsent files older than a day; show the server's reason.

---

## Medium

### M-1. Enter in the "Knowledge title" box sends the chat message

- **Where:** `frontend/src/components/agent/AgentAttachments.tsx:276-277` (a plain input);
  it renders inside the composer form at
  `frontend/src/components/agent/AgentWorkspace.tsx:966-971` and `:1012`.
- **Scenario:** the user attaches a PDF, corrects the suggested title and presses Enter.
  The message is sent (with "Please review the attached files." if the box was empty,
  `:423`), the tray clears, and nothing is saved to Knowledge.
- **Likelihood:** high.
- **Fix:** handle Enter on that input to call save, or render the card outside the form.

### M-2. Upload errors are all the same, and a failed file is dropped without warning

- **Where:** `AgentWorkspace.tsx:559-563` (error ignored, always "retryable"); `:104` and
  `:1022-1027` (Send stays enabled while an item is in error); `:477` (the whole tray is
  cleared after a reply, including a file pasted during the wait).
- **Scenario:** the user attaches two charts, one fails, types "compare these" and sends.
  The agent answers about one chart. Separately, a scanned PDF with no text shows "Try
  again" for ever.
- **Likelihood:** medium.
- **Fix:** show the server's reason and offer Retry only for network or server errors;
  block Send, or ask, while an item is in error; clear only the files that were sent.

### M-3. The setup page says "no execution is authorized" for strategies the bot trades

- **Where:** `frontend/src/app/(app)/strategies/setups/[id]/page.tsx:53-54` (SFP) and
  `:62-64` (D-line), both unconditional. The same page can show the linked trade and its
  P&L at `:100-111`.
- **Also on this page:** raw ISO timestamps (`:48`), raw internal values for state,
  direction and reasons (`:40-51`), `Number(fraction) * 100` with no rounding (`:68`,
  `:70`, for example `30.000000000000004%`), unformatted P&L (`:110`), and a "Governed
  Candidate" link (`:92-98`) that redirects to the Bot page.
- **Likelihood:** certain when a setup is opened for a traded strategy.
- **Fix:** show the sentence only when the strategy really is research-only; format the
  values with the helpers used elsewhere; remove the link.

### M-4. SFP "Minimum level strength" shows "200%"

- **Where:** `frontend/src/lib/strategy-rules.ts:85` (formatted as a percentage, `:35`);
  `backend/src/app/strategy_brain/sfp/contracts.py:104` (default `2`);
  `backend/src/app/strategy_brain/sfp/detector.py:380` (compared with a points score).
- **Likelihood:** certain on SFP rules with the default.
- **Fix:** format as points.

### M-5. The Bot page can show "On" while trading is paused or the state is unknown

- **Where:** `frontend/src/components/autonomous/BotSettings.tsx:78`
  (`killSwitchStatus?.active === true`); `frontend/src/contexts/AppContext.tsx:254` (the
  header uses `execution_blocked`).
- **What can go wrong:** with a global pause, the header says "Paused" and the Bot tile
  says "On". When the pause status failed to load, the tile also says "On". The Dashboard
  handles this case with "Pause unknown".
- **Likelihood:** on every failed or slow status read; the global case is rare.
- **Fix:** use `execution_blocked` and add an "unknown" state.

### M-6. The strategy grid says "Trading" without checking approval or pause

- **Where:** `frontend/src/components/autonomous/BotStrategyGrid.tsx:75-81`.
- **What can go wrong:** a cell is "Trading" when the strategy is enabled and its
  timeframe is in the worker's scope. Approval status, the bot's own strategy selection
  and the pause are not considered.
- **Related, UNVERIFIED in effect:** the list behind this grid and the Strategies page
  reads at most 50 strategies, ordered by id
  (`backend/src/app/strategy_brain/service.py:392-395`). Past 50, strategies vanish from
  both pages with no notice.
- **Likelihood:** medium.
- **Fix:** include approval and pause in the cell status; page or raise the cap.

### M-7. The monthly Telegram review points to a Lessons section that does not exist

- **Where:** `backend/src/app/services/demo_monthly_lessons.py:151`;
  `frontend/src/lib/navigation/phase-b-redirects.ts:85-86` (`/lessons` redirects to
  Trades). The lesson API methods in `frontend/src/lib/api/index.ts` have no caller.
- **What can go wrong:** lessons are saved as "pending review". The app lists them as
  "Lesson awaits review" in alerts but offers no way to accept or reject them. I saw these
  items on Settings → Alerts in the local run.
- **Likelihood:** certain each month.
- **Fix:** add accept and reject to the alert item, or change the Telegram text.

### M-8. Long lists are cut off without saying so

- **Where and what:**
  - Trades table: 200 rows per source, total ignored
    (`frontend/src/components/journal/TradesScreen.tsx:27`, `:57`).
  - Stats by strategy: the server returns 50 groups by default
    (`backend/src/app/api/routes/journal.py:373`) and the group totals are added up from
    that page only (`frontend/src/lib/strategy-stats.ts:54-64`), while "Overall" covers
    everything.
  - Stats over 5,000 closed trades keeps the oldest 5,000
    (`backend/src/app/repositories/journal_trades.py:508-509`); the warning is returned
    but `TradeStats.tsx` never shows it. The Dashboard keeps the newest and says so.
  - Agent → Documents shows the first 50 parts of a document, about 25,000 characters
    (`frontend/src/components/agent/DocumentsPanel.tsx:104`), with no "more".
  - "My BloFin trades" on the Bot page asks for 5 rows by creation date and then filters
    and re-sorts (`frontend/src/components/autonomous/MyBloFinTrades.tsx:22-27`), so it
    can show fewer than five or older trades.
- **Likelihood:** documents, high for anything over about eight pages; the others grow
  with history.
- **Fix:** show "N of M" and a "more" control; request all strategy groups; show the
  truncation warning.

### M-9. Telegram stays "Not connected" after the user connects

- **Where:** `frontend/src/components/NotificationSettingsPanel.tsx:47-49` (status loaded
  once), `:93-108` (enrolment only stores the token), `:136-142` (reload only from the
  error state).
- **Scenario:** the user sends the token to the bot. The page still says "Not connected"
  and offers a new token, so they enrol again.
- **Likelihood:** high on first connect. Which server field changes after enrolment is
  UNVERIFIED.
- **Fix:** poll while a token is pending, or add "Check connection".

### M-10. Trade detail: prices rounded to two decimals, and edits lost on save

- **Where:** `frontend/src/components/journal/JournalTradeScreen.tsx:61-62` and `:68-77`
  (prices go through the money formatter, and "USDT" is appended even to a dash);
  `:38-45` (any reload resets the strategy tag, grade and notes fields).
- **Scenario:** an entry of 2.4137 shows "2.41 USDT" here and 2.4137 in the Trades table.
  An open trade shows "— USDT". The user types a tag and notes, then saves a reflection,
  and the unsaved tag fields are reset.
- **Likelihood:** high for coins priced between 1 and 100.
- **Fix:** use the price formatter; add the unit only when there is a value; reset the
  fields only when the trade changes.

### M-11. On a phone, the Trades page slides sideways into empty space (measured)

- **Where:** `frontend/src/components/journal/JournalTradesTable.tsx:92` (a
  screen-reader-only span in the last column); `frontend/src/components/ui/data-table.tsx:52`
  (the scroll wrapper is not `relative`).
- **What can go wrong:** the hidden span is absolutely positioned, so it escapes the
  table's scroll box and widens the page. At 375 px the page was 717 px wide.
  Screenshot: `ui/phone-trades-overflow.png`. Any table with a hidden label in a far
  column has the same problem.
- **Likelihood:** certain when the table has rows.
- **Fix:** add `relative` to the wrapper in `data-table.tsx`.

### M-12. Watchlist save cannot recover from a conflict

- **Where:** `frontend/src/components/WatcherWatchlistSection.tsx:349-357`;
  `backend/src/app/repositories/watcher_watchlist.py:61-62`.
- **What can go wrong:** on any failure the page shows "Couldn't save. Try again." and
  keeps the old revision, so each retry fails the same way. Validation messages (a symbol
  typed as `BTC`, more than five coins) are hidden too.
- **Likelihood:** medium (two tabs, or a wrong symbol).
- **Fix:** show the server's message; on a conflict, offer Reload.

### M-13. The Bot per-strategy stats endpoint is unused and computes win rate a third way

- **Where:** `backend/src/app/services/autonomous_strategy_stats.py:36-45` and `:210`;
  `frontend/src/lib/api/index.ts:1432-1433` (no caller).
- **What can go wrong:** this was part of a finding in the last audit. The win rate is
  still wins divided by all closed trades, over seven sources including manual and
  imported. In the test set it returned 4 wins of 8 and "50%" where Stats says 80% (see
  H-1). Nothing shows it today, so there is no user impact yet.
- **Likelihood:** only if someone wires it up again.
- **Fix:** delete the endpoint, or make it use the shared calculation from H-1.

---

## Low

- **L-1. Links that go nowhere useful.** "Back to strategy"
  (`AgentWorkspace.tsx:714`) and "Open saved strategy" (`StrategyDraftReview.tsx:76`)
  redirect to the chat the user is already in. "Ask Agent" and "Discuss a strategy" pass a
  `discuss` parameter that nothing reads (`FamilyCard.tsx:136`, `strategies/page.tsx:82`).
  The agent says memory notes are "editable in Settings > Memory"
  (`backend/src/app/interactive_agent/service.py:575`); they are under Agent → Memory.
  Invitation emails link to `/invitations/accept`, which has no page
  (`backend/src/app/services/account_service.py:364`); no screen creates invitations
  today.
- **L-2. The calendar does not say which timezone it uses.** Days follow the risk-settings
  zone, else the browser (`frontend/src/lib/timezone.ts:38-48`). Measured: a trade closed
  at 23:30 UTC on the 29th shows on the 30th in Berlin and on the 29th in UTC. Telegram
  daily summaries use UTC days, so a day's total can differ between the two.
- **L-3. One thing, several names.** Trades / Journal / "Journal trade"; Pause / "kill
  switch" / "Activate organization kill switch?" (`KillSwitchButton.tsx:113`), with the
  placeholder "Resume paper trading" on a BloFin demo account (`:143`). Knowledge
  categories are "Trading playbook / Risk policy / General note" in chat, "Rules /
  Strategies / News & Analysis / Lessons" on the Knowledge page, and a third set in a
  server message (`backend/src/app/services/knowledge_file_import.py:138-140`).
- **L-4. Internal wording on screen.** "Request state: turn_running"
  (`AgentWorkspace.tsx:917-920`); "Stored · Search pending" and "N chunks"
  (`KnowledgeDocumentCard.tsx:75`, `KnowledgeDetailPanel.tsx:94-126`); raw error codes and
  "supervised manual BloFin demo test" in the New demo order sheet
  (`ManualDemoTest.tsx:121-125`, `:181-183`); raw `long · closed` in the simulator
  activity list (`TraderDashboardView.tsx:488`); "Time (Tunis)" hard-coded
  (`SfpDetailsForm.tsx:106`). The attachment-limit notice appears as a red send error.
- **L-5. Float artefacts.** `ManualDemoTest.tsx:131` multiplies contracts by the contract
  size with plain numbers (9 × 0.001 shows `0.009000000000000001 BTC`).
- **L-6. Memory notes.** Delete acts at once with no confirmation, and a failed save
  closes the editor (`MemoryNoteItem.tsx:28-34`, `:80-82`).
- **L-7. Search boxes tied to the URL.** Knowledge and Trades search update the address on
  every key and reload the list each time (`JournalKnowledgeWorkspace.tsx:377-382`,
  `TradesScreen.tsx:129-130`). Knowledge filters only the 50 documents on the current
  page, so "No matching entries." can be wrong.
- **L-8. Errors shown as empty states.** A failed sync-status read shows "Not synced yet"
  and an unverified account shows "No fills." (`BloFinSyncLine.tsx:26-41`, `:75`). The
  leverage control shows "Not saved. Try again." for every cause, and gives non-owners a
  greyed control with no reason (`DemoLeverageControl.tsx:37-61`). While alert preferences
  load, all switches read "On" (`NotificationSettingsPanel.tsx:209-213`).
- **L-9. The Knowledge page has no link to it.** It is reachable only by URL. "Retry
  indexing" exists only there. Its "Related lesson" and "Related journal entry" links land
  on the plain Trades list (`knowledgeDisplay.ts:115`, `:131`).
- **L-10. Unused code.** About 41 frontend files (roughly 5,300 lines) are reachable from
  no page, many with passing tests: the limits cards (H-2),
  `lib/canonical-decision/*`, most of `components/workflows/*`, `components/portfolio/*`,
  `DisciplineAnalysisPanel`, `ExperimentDraftPanel`, `lib/setup-types.ts`. About 210 of
  276 methods in `frontend/src/lib/api/index.ts` have no caller, including whole areas
  (billing, approvals, proposals, lessons, backtests) and `alerts.markRead`, so alerts
  cannot be marked as read. These counts come from an import-graph and name search and may
  miss a dynamic use.

---

## Checked and found sound

- **Build health.** Lint, type check, 1,340 unit tests and the API drift check all pass.
- **Dashboard maths.** Win rate, expectancy, profit factor, average win and loss, day win
  rate, drawdown, recovery and the score all come from one classifier and re-derive by
  hand from the test set. The calendar days, weekly totals, monthly total and the
  cumulative curve agree with each other and with the KPI cards (measured).
- **Pending P&L is never invented.** A closed trade with no P&L from BloFin is counted,
  shown as "pending", and left out of every money figure. Cancelled orders are dropped
  from the Dashboard.
- **Dashboard ordering and limits.** Rows are read newest-first and reversed before the
  drawdown walk. When capped, the Dashboard says "Newest N trades since …".
- **Help texts match the code.** "After fees and funding", "breakeven trades are left
  out" and "flat days are left out" are true of the calculations.
- **Score is withheld under five trades** and the small-sample warning shows under thirty.
- **The fix for bot trades missing from the BloFin card** is present: the card reads a
  combined figure and shows a note such as "7 bot + 1 hand trade". I could not exercise it
  without a BloFin account (see below).
- **API contract.** Every hand-written API call matches a path and method in the generated
  schema. No live screen reads a field the backend does not return.
- **Navigation.** Every menu entry, command-menu entry and legacy redirect resolves to a
  real page, apart from the cases in L-1 and H-2. No Telegram message builds an app URL.
- **States.** Dashboard, Trades, Stats, Bot, Agent tabs, Knowledge and Settings each
  separate loading, error and empty, apart from L-8.
- **Attachments.** Size, type and count limits match the backend. A suggestion never
  overwrites what the user typed. "Saved to Knowledge" appears only after the save
  succeeds. Double sends are guarded.
- **Leverage.** The 1 to 10 choices match the server ceiling, and a failed save reverts.
- **Pause button.** It changes only on a confirmed server reply and requires a reason.
- **Phone width.** Ten of eleven pages had no sideways overflow at 375 px (M-11 is the
  exception). Touch targets on the calendar and navigation are 44 px or more.
- **Accessibility basics.** Icon-only buttons have labels, charts have text alternatives
  and a data table, the calendar cells have full spoken labels, and dialogs and the mobile
  drawer trap focus.
- **Sample data** is behind an explicit switch and always badged.

## What I could not check

- **Anything that needs BloFin, Telegram or a real model.** The BloFin account card with
  real figures, activity, sync, fills, coins against contracts on real rows, Telegram
  enrolment, voice, and real agent replies. This includes H-3, which rests on reading the
  code.
- **The earlier fixes for partial exits shown in coins and for bot-trade P&L** were read
  on the display side only, not exercised with real data.
- **Bot trades in the Trades table.** My synthetic bot rows had no execution record, so
  the table (correctly) left them out. The table was exercised with hand trades only.
- **The "Calm / Loss limit reached" strip on the Dashboard.** I did not trace which trades
  feed it for the demo account.
- **Agent, Knowledge, Memory and Strategies pages with real content.** Locally they were
  empty; their findings come from the code.
- **Keyboard-only and screen-reader passes** were not done by hand; only labels and roles
  were read.
- **Safari and real phones.** Only Chromium was used.
- **The Notion Agent Reports entry** required by `AGENTS.md` was not filed: this session
  has no Notion access. This file is the record.
