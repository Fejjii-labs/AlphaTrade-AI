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

## Outcome (added after the tables were read; the section above is unchanged since commit `3a25d031`)

- Dev v2 rebuilt: the build printed `ceb1939b66e6` (791 trades); `build_entry.py --set dev`
  printed entry detail `0482c9fc6b34` and refused `6f09cac1c2ff`. The limit-entry base came out at
  +21.7R, as on 12-15 Dec.
- **One slip, disclosed:** the first print of the same 4 tables (13 groups) ran before the
  companion file was attached, so it showed the plain baseline instead of the limit-entry base.
  The same two groups lost in both years there (Nested 30m, stage N3). The tables were then
  printed once on the declared base. No other table was printed.
- Net R on the limit-entry base, year 1 / year 2 / total:

| Group | Trades | Year 1 | Year 2 | Total | Qualifies? |
|---|---|---|---|---|---|
| T1 long / short | 424 / 367 | -17.0 / +2.6 | +15.3 / +20.7 | -1.7 / +23.4 | no: longs made money in year 2; shorts made money in both years |
| T2 15m | 263 | -24.4 | +31.4 | +7.1 | no |
| T2 30m | 243 | -5.7 | -6.2 | -11.9 | no: loses both years, but Nested 30m is judged on the holdout, and 11.9R < 22.1R |
| T2 1h | 285 | +15.7 | +10.8 | +26.5 | no |
| T3 N2 / N4_PLUS | 540 / 22 | -10.2 / -0.2 | +21.1 / +7.6 | +10.9 / +7.4 | no |
| T3 N3 | 85 | -10.7 | -6.1 | -16.8 | no: loses both years, but stage N3 is judged on the holdout, and 16.8R < 22.1R |
| T3 D-line (no stage) | 144 | +6.7 | +13.3 | +20.1 | no |
| T4 00-05 / 06-11 / 12-17 / 18-23 UTC | 195 / 206 / 204 / 186 | +2.8 / -9.7 / +1.9 / -9.2 | +7.7 / +8.6 / +16.6 / +3.1 | +10.5 / -1.2 / +18.5 / -6.2 | no: every block makes money in year 2 |

- **No group qualifies. No candidate is registered and nothing is run on dev or the holdout.**
