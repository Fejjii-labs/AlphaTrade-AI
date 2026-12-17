# Pre-registration, nightly loop 17 Dec 2026: angles the 15 and 16 Dec checks did not tabulate

Written, committed and pushed before the data was built and before any number was read tonight.
Research only.

## Set-up

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  must print the registered fingerprint. Companion files with `build_entry.py --set dev` must
  print entry detail `0482c9fc6b34` and refused `6f09cac1c2ff`. Config `70c8b0e23495`.
  Holdout v2 stays locked and is not built.
- Owner ideas from the app: none (export: 0 ideas, 0 waiting). No idea links or outcomes.
- N = min(5, max(3, 0)) = 3. Leaving every slot unused is the expected outcome.
- No harness change.

## Base

The same base as 12-16 Dec: the leaderboard's `nested-limit-signal-close` rule at 3 bps
(per-trade net R from `run.replay_all`, dev only). Year 1 = 2023-11..2024-10, year 2 =
2024-11..2025-10, as in the config's dev periods.

## Tonight's tables (fixed now, before reading any number)

Only angles the 15 and 16 Dec reports did not tabulate. Bins are fixed here, not taken from the
data.

| Table | Groups | Definition |
|---|---|---|
| T1 D-line x stop distance | 4 | stop % of entry: < 1%, 1-2%, 2-3%, >= 3% |
| T2 D-line x 4h trend strength | 4 | (last closed 4h close - its EMA-50) / 4h ATR(14), signed so + = with the trade: <= -1, -1..0, 0..+1, > +1 |
| T3 Nested 15m x session | 3 | signal hour UTC: 00-07, 08-15, 16-23 |
| T4 Nested 15m x daily trend | 2 | last closed daily close (from 4h candles, day = 00:00 UTC) vs its EMA-50: with / against the trade direction |
| T5 after a recent loss on the same coin | 2 | the coin's previous trade in the set (any family, exited before this signal, base outcome) lost money and exited within 24h of this signal / otherwise |

**5 tables, 15 groups** (plus an "unknown" row where a value cannot be computed, shown but never
eligible). Each group: trade count, net R in year 1, year 2 and total. Printed by one scratch
script outside the repo; nothing written to the lab. No candidate is scored, no threshold varied,
no pairs.

## What would qualify a group for a candidate

All four, decided now:

1. it loses money in **both** dev years on the limit-entry base;
2. it loses at least **22.1R** in total (the 15 Dec size bar);
3. it is not a refinement of a filter already judged on the holdout (coins ZEC/HYPE, Nested 30m,
   4h trend on Nested 1h, stage N3, volatility top quartile, stops over 4%) and not the 1h-level
   filter;
4. the current candidate schema can skip exactly that group, without an approximation (rule 6 of
   "Owner ideas" applied to our own ideas too). Note before reading: `filters.max_stop_pct` and
   `filters.hours_utc` act on every family, `filters.trend_4h` only keeps with-trend trades, and
   there is no daily-trend or recent-loss key, so T1-T5 groups are expected to be inexpressible as
   isolated groups. A harness change is the owner's decision, not tonight's.

If a group qualifies, its candidate is the limit entry plus that one skip, fixed and committed
before the run, run once on dev, and on the holdout once only if it passes dev. If none qualifies,
nothing is registered and nothing is run.

## Outcome (added after the tables were read; the section above is unchanged since commit `154cc02d`)

- Dev v2 rebuilt: the build printed `ceb1939b66e6` (791 trades); `build_entry.py --set dev`
  printed entry detail `0482c9fc6b34` and refused `6f09cac1c2ff`. The limit-entry base came out at
  +21.7R, as on 12-16 Dec. The tables were printed once.
- T1's `< 1%` bin is empty (no D-line trade has a stop under 1%), so **14 groups** were printed
  (plus 2 "unknown" rows of 1 and 7 trades).
- Net R on the limit-entry base, year 1 / year 2 / total:

| Group | Trades | Year 1 | Year 2 | Total | Qualifies? |
|---|---|---|---|---|---|
| T1 D-line stop 1-2% | 50 | -9.0 | +5.8 | -3.2 | no: made money in year 2 |
| T1 D-line stop 2-3% | 51 | +16.4 | +13.6 | +30.1 | no |
| T1 D-line stop >= 3% | 43 | -0.7 | -6.1 | -6.8 | no: loses both years, but 6.8R < 22.1R, it overlaps "stops over 4%" (judged on the holdout) and `max_stop_pct` cannot isolate D-line |
| T2 D-line 4h trend <= -1 ATR | 41 | +11.5 | +13.2 | +24.7 | no |
| T2 D-line 4h trend -1..0 ATR | 21 | -4.2 | -5.2 | -9.4 | no: loses both years, but 9.4R < 22.1R and no key can express it |
| T2 D-line 4h trend 0..+1 ATR | 29 | -3.7 | +0.6 | -3.1 | no |
| T2 D-line 4h trend > +1 ATR | 52 | -0.7 | +4.7 | +4.0 | no |
| T3 Nested 15m 00-07 UTC | 90 | +5.2 | +10.0 | +15.2 | no |
| T3 Nested 15m 08-15 UTC | 75 | -17.6 | +9.2 | -8.4 | no: made money in year 2 |
| T3 Nested 15m 16-23 UTC | 98 | -12.0 | +12.2 | +0.3 | no |
| T4 Nested 15m with daily trend | 177 | -22.6 | +21.1 | -1.5 | no |
| T4 Nested 15m against daily trend | 79 | -2.3 | +9.9 | +7.7 | no |
| T5 after a loss on the coin <= 24h | 173 | -0.9 | +8.2 | +7.4 | no |
| T5 otherwise | 618 | -13.5 | +27.8 | +14.3 | no |

- **No group qualifies. No candidate is registered and nothing is run on dev or the holdout.**
