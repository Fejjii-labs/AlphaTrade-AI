# Research → Results: comparison charts

Status: plan (2026-12-04). Branch `claude/research-results-charts`. Research display only: no
trading code, no bot setting, no order path, no call to BloFin, Render or Telegram.

## What and why

Results lists every lab run as one row of totals (change in R per trade, losers saved, winners
broken). The totals do not show *which* trades a candidate changed or what the change looked like
on the chart. This adds, for one opened run:

1. **One trade, two versions.** The same trade replayed with the current rules (left) and with the
   candidate (right; stacked on a phone): candles with 15m / 30m / 1h / 4h buttons, entry, initial
   stop, targets, exits, and the R of each version.
2. **Two sortable lists**: losing trades the candidate improved, and winning trades it made worse.
   Clicking a trade opens view 1.
3. **Three small bar charts** of the change in R per trade by coin, by period and by timeframe,
   each bar labelled with its value and its number of trades.

## What the stored results hold today

`research/lab/results/<hash12>_<set>.json` holds aggregates only: totals and the breakdowns by
period, coin, family and timeframe at 0 / 3 / 5 bps. It holds **no per-trade rows** (no R per
trade, no levels, no fills). So:

- view 3 can be drawn for every stored dev run from what is already stored;
- views 1 and 2 need per-trade detail that no stored run has.

## Data flow

```
run.py (dev set only) ──> results/<hash12>_dev_detail.json      new, small, additive
export_web.py ──────────> frontend/src/lib/research-lab/research-lab.json   (+ "detail" per run)
                 └──────> frontend/public/research-lab/runs/<hash12>_dev.json   one per run
browser: open a run ──> fetch /research-lab/runs/<file> (on demand, same origin)
         open a trade ─> GET /research/day-review/candles (owner route, existing)
```

- **Lab (separate commit).** `replay_trade` also returns the ladder it used and the fills
  `simulate` already computes. A new `research/lab/detail.py` turns the two replays at the primary
  slippage into the detail file: the 50 biggest improvements among baseline losers and the 50
  biggest regressions among baseline winners, each with entry, initial stop, targets, fills
  (time, fraction, price, stop or target) and R for both versions. `run.py` writes it next to the
  result for unlocked sets. Scoring (`stats.compare`), the result JSON, the leaderboard row and
  the candidate hash are not touched; tests pin that.
- **Export.** `export_web.py` writes one file per dev run whose stored result still belongs to
  that leaderboard row (same hash, set and `run_at`). The file holds the breakdowns (from the
  stored result) and, when a detail file with matching hash / set SHA / config SHA exists, the
  two trade lists. Each run in `research-lab.json` gains `detail: {file, trades} | null`. The
  export stays a pure function of committed files; `--check` and
  `backend/tests/test_research_lab_web_export.py` also cover the per-run files (stale, missing
  and orphaned files fail).
- **Candles are not shipped.** The page reads them from the existing owner route
  `GET /research/day-review/candles`. It already takes any `start` / `end`, reads Binance USD-M
  public klines by time, and bounds a window to 500 closed candles (15m: 5.2 days, 30m: 10.4,
  1h: 20.8, 4h: 83). That serves 2023–2025 windows, so no new route is planned; a backend test
  pins a 2024 window. If that turns out wrong, the fallback is a bounded variant (window at most
  7 days) with tests.

## Size budget

- Per-run file: at most 100 trades. Budget **≤ 120 kB** raw each: `export_web.py` halves
  both lists until a file fits (the totals stay), and a test checks the committed files. Fetched
  only when a run is opened, with the run's timestamp in the query so a re-run is never served
  from a cached copy. Nothing is added to the JS bundle except the `detail` pointer per run.
- No candles, no full trade set, no per-trade rows beyond the two top-50 lists.

## Holdout

The locked holdout is never opened or run for this work. `run.py` writes no detail file for a
locked set and `export_web.py` writes no per-run file for a holdout row, so a holdout run (past or
future) shows exactly what the leaderboard shows. The page says so.

## Older runs

The 21 stored dev runs get their **breakdown charts** from the aggregates already stored. Their
**trade lists** are added only if an offline replay reproduces the stored numbers exactly:
`research/lab/backfill_detail.py` rebuilds nothing itself; given a data folder whose `dev.json`
matches the stored set SHA-256, it replays the stored candidate, recomputes `stats.compare` at
every slippage level and writes the detail file only when the result equals the stored `levels`
exactly (and the config SHA matches). It never appends a leaderboard row, never rewrites a result
file and refuses a locked set. Runs that cannot be reproduced show "Trade-by-trade detail is
available for new runs." The outcome of the attempt is recorded in the PR.

## Guests

Guest demo users see Results read-only: lists, breakdowns, levels and R come from static files.
The candle route answers guests with synthetic sample candles (`sample: true`), which would not
match real historical levels, so the page hides the chart for a guest and shows a short note
instead. The guest gate is not changed.

## Test plan

- Lab: `research/lab/tests/test_detail.py` — list selection and order, caps, skipped trades,
  determinism, no detail for a locked set, result JSON / leaderboard / hash unchanged by the
  detail, backfill refuses on any mismatch.
- Export: per-run files deterministic, `--check` catches stale / missing / orphan files, size
  budget, holdout rows get no file, existing `research-lab.json` fields unchanged.
- Backend: the candle route serves a 2024 window and still refuses more than 500 candles.
- Frontend (vitest): lists and sorting, opening a trade, two panels with levels and R, timeframe
  buttons, breakdown bars with counts, lazy loading (no fetch until a run is opened), empty and
  error states, "detail available for new runs", guest note without a chart, stacked phone layout.
- Gate: `scripts/ci-local.sh` on `alphatrade_test_audit`, then `pytest research/lab/tests`.
