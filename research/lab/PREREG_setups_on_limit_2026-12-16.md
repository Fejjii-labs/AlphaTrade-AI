# Pre-registration, nightly loop 16 Dec 2026: a short check for a skip that loses in both dev years

Written, committed and pushed before any number was read tonight. Research only.

## Set-up

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  must print the registered fingerprint. Companion files with `build_entry.py --set dev` must
  print entry detail `0482c9fc6b34` and refused `6f09cac1c2ff`. Config `70c8b0e23495`.
  Holdout v2 stays locked and is not built.
- Owner ideas from the app: none (export: 0 ideas, 0 waiting). No idea links or outcomes.
- N = min(5, max(3, 0)) = 3.
- No harness change.

## What the 15 Dec check already settled

Five tables (26 groups) on the Nested limit-entry base found only Nested N3 15m and N3 30m losing
in both dev years; stage N3 is already judged on the holdout. Those numbers are known and are
not re-read as a source for a filter.

## Tonight's tables (fixed now, before reading any number)

Only groups a candidate could actually skip with the current schema, as a whole, are useful: the
`skip` keys act on every family at once, so a group that a rule cannot isolate cannot become a
candidate. Tonight looks at each expressible skip dimension **across all families together**, on
the same base as 12-15 Dec: the leaderboard's `nested-limit-signal-close` rule at 3 bps.

| Table | Groups | Schema key it maps to |
|---|---|---|
| T1 direction, all families | 2 (long, short) | `skip.directions` |
| T2 timeframe, all families | 3 (15m, 30m, 1h = Nested 1h + D-line) | `skip.timeframes` |
| T3 stage, all families | 4 (N2, N3, N4_PLUS, D-line's own value) | `skip.stages` |
| T4 6-hour UTC block, all families | 4 (00-05, 06-11, 12-17, 18-23) | `filters.hours_utc.deny` |

**4 tables, 13 groups**, each split by dev year (year 1 = 2023-11..2024-10, year 2 =
2024-11..2025-10), net R per group. Printed by one scratch script outside the repo (dev only,
nothing written to the lab). No candidate is scored, no threshold is varied, no pairs.

## What would qualify a group for a candidate (the 15 Dec bar)

All three, decided now:

1. it loses money in **both** dev years on the limit-entry base;
2. it loses at least **22.1R** in total (the limit entry gives +17.4R of the +39.6R the
   pass rule needs at +0.05R per trade over 791 slots);
3. it is not a refinement of a filter already judged on the holdout: no coin, no Nested 30m (so
   T2's 30m group is shown but cannot qualify), no 4h trend on Nested 1h, no stage N3 (so T3's
   N3 group cannot qualify), no volatility, no stop distance; and not the 14 Dec 1h-level filter.

A qualifying T4 block would be a new hours window, a second variant of the 12 Dec quiet-hours
idea; it is registered only if it meets 1-3, and the report must say so.

If a group qualifies, its candidate is the limit entry plus that one skip, fixed as above, run
once on dev, and on the holdout once only if it passes dev. If none qualifies, nothing is
registered and nothing is run.
