# Plan: Research "Week review" tab

Branch `claude/research-week-review`. Written before the code, as `AGENTS.md` asks.

**Request (Sofien, 13 Dec 2026).** Review every trade the bot took in a week, see each on a
chart with entry, stop and take-profits, see where a better stop or entry would have been, write
conclusions and keep only the conclusions. This adds a **Week review** tab to Research, next to
Day review / Ideas / Results, reusing the Day review chart, side panel, candle route and simulation
rules.

## What the tab shows
- **Week picker**: Monday to Sunday, UTC. Default is the current week; previous and next week
  buttons (next is off on the current week). A "hand-placed demo trades" toggle, off by default.
- **Trades of the week**: every BloFin demo bot trade of the week from the Journal (and, with the
  toggle, hand-placed demo trades). Coin, side, strategy, timeframe, entry time and price, stop,
  TP1/TP2/TP3, exit, result in R and net P&L. Cards on a phone, a table on desktop (shared
  `DataTable`, whose scroller stays `relative`).
- **Trade chart**: clicking a trade opens the Day review side panel layout (bottom sheet on
  phone) with the same `CandleChart`, the same 15m/30m/1h/4h buttons and the same candle route;
  entry, stop and TP lines, entry / TP fill / exit markers.
- **Where would it have been better** (per trade, from candles, in R, no fees; see "Rules").
- **Week summary**: trades, wins and losses, total R, by strategy, by coin, average MFE and MAE,
  losers that were never in profit versus in profit then reversed.
- **Week conclusions**: a notes box per week, saved for good, and one "Turn into an idea" button
  that opens the Ideas form prefilled with the note (the owner still confirms the idea).

## Data
- **Trades** are `journal_trades` rows of the bot organization, never a guest sandbox. Bot =
  `source = paper_execution` with an execution lifecycle, inside the Journal's Demo scope
  (`scope_rules(DEMO)`, i.e. BloFin demo evidence). Hand = the other Demo-scope sources
  (`manual_demo_test`, `blofin_demo_manual`, demo-reconciled `manual`). The real-money mirror is never
  read. A trade belongs to the week of its `entry_time`; unfilled / cancelled rows are not trades
  (same rule as `journal_trade_figures.is_unfilled_order`). Result in R is `day_review_setups.real_r`
  (net P&L over planned risk, else price move over stop distance). TP fills come from
  `position_exit_events` when the bot recorded them.
- **Candles**: Binance USD-M public klines, 5-minute, through the same allowlisted read-only
  client and shared rate budget as Day review (`binance_candle_reader`). Per coin only the
  windows the week's trades need (entry to exit plus N trigger candles), merged, capped at 40
  request pages per week; trades beyond the cap say so. Chart candles reuse
  `/research/day-review/candles` unchanged.

## Rules for "where would it have been better" (no fees, no funding)
- Path = 5-minute candles that overlap the trade (the candle holding the entry, up to the one
  holding the exit; an open trade runs to the last closed candle). Stop before targets inside a
  candle, as in Day review.
- Risk (1 R) = |entry price - planned stop|. All numbers are in R of that risk.
- **MFE**: best move in the trade's favour up to the exit. **MAE**: worst move against it up to
  the candle that first reached TP1, or the exit if TP1 was not reached.
- **Take-profits**: each planned TP is "reached during the trade", "reached after the exit"
  (within the next **N = 48 trigger candles**, i.e. 48 x the trade's own timeframe, read from 5m
  candles), or "not reached". Stated on the page, with how many candles exist yet when the week
  is recent.
- **Stopped trade** (closed at a loss): the smallest wider stop that would have survived until
  price reached TP1 = the worst move against the entry up to the TP1 candle, rounded up to the
  next 0.01 R (a stop is hit when price touches it), only if TP1 was not already reached before the
  exit and was reached within N candles after it; also shows what TP1 would then pay.
- **Winner**: how much further price ran past the final exit price within N candles, in R.
- "In profit" for the never-in-profit / reversed split = MFE of at least 0.1 R.

## Storage
- `research_week_notes` (migration, additive): one row per organization and week (`week_start`
  Monday date; `unique(organization_id, week_start)`), `text`, `user_id`, timestamps. Kept like the
  feedback labels: in `fresh_start_purge` KEEP, in `KEEP_FOREVER_TABLES`, never deleted by the API.
- **Computed weeks are not stored.** They are cached in-process for 10 minutes (60 minutes when
  every trade of the week is closed and its window is complete), single-flight. So there is no new
  retention policy; nothing but the owner's text is persisted.

## API (owner only, tenant-scoped, read-only apart from the note)
- `GET /research/week-review?week_start=&include_hand=` -> trades, summary, note, N, sample flag.
- `PUT /research/week-review/note` -> `{week_start, text}` (<= 4000 chars). No delete.
- Guest sandbox: a synthetic sample week built in code (same simulation code, sample candles),
  note box read-only. Nothing places or changes an order, calls BloFin or sends Telegram.

## Frontend
`components/research/week-review/*` (WeekReview, TradeList, TradePanel, WeekSummary, WeekNotes),
`lib/research-week-review.ts`, `lib/api/research-week-review.ts`; `ResearchSection` gets the tab
(`?tab=week`); `IdeaForm` accepts a prefilled text (`prefillFromParams` reads `text`).

## Deviations to review
- One open migration PR exists (#601). Whichever merges second re-points its `down_revision`.
- Computation runs in the request (cached), not in the worker: it is a read of a few windows, and
  nothing computed is stored.

## Additions from the owner (13 Dec, after the plan)
- **Whole-trade chart window**: starts about one trade duration (at least 30 candles) before the
  entry, ends about one duration (at least the N look-ahead candles) after the exit or now; default
  timeframe is the trade's own, or the smallest that fits 500 candles (with a "more history" note).
  When a window passes the cap the padding shrinks, never the trade.
- **Scroll to load more** in the shared `CandleChart` (`onNeedMore`, `viewKey`): the next 500
  older / newer candles are read at the edges, debounced, one at a time, stopping at the last
  closed candle. Day review's setup panel uses it too.
- **5m and 1D** chart timeframes on the shared controls and the candles route (Binance `5m`,
  `1d`, same client and 500-candle cap).
