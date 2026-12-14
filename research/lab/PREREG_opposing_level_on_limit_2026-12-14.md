# Pre-registration, nightly loop 14 Dec 2026: a 1h level in the way, on top of the Nested limit entry

Written, committed and pushed before any candidate run. Research only.

## Set-up

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  printed the registered fingerprint. Config `70c8b0e23495`.
- Owner ideas from the app: none (export: 0 ideas, 0 waiting). No idea links or outcomes.
- N = min(5, max(3, 0)) = 3. **One slot used, two left unused** (reasons below).
- No harness change.
- Bar (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all 791 slots (+39.6R) and
  better in both dev years.

## The holdout is partly spent

The holdout v2 (`481647ac3bc4`) has been opened four times: on 12 Dec for `limit-skip-zec-hype`,
on 13 Dec for `limit-skip-30m-n1h-trend`, `limit-skip-n3-vol-top-quartile` and
`limit-skip-n3-stop-over-4pct`. No refinement of their filters is pre-registered tonight: no coin
skip, no Nested 30m skip, no 4h-trend rule on Nested 1h, no stage N3 skip, no volatility cut, no
stop-distance cut. Tonight's candidate keeps the limit entry (the shared base of those four) and
adds a filter none of them used.

## How the candidate was chosen (the selection is part of the record)

The 13 Dec candidates were picked from 78 pairs scored on dev. Tonight the look at the data was
kept small and declared before any number was read:

- **What was looked at.** One scratch script (outside the repo, dev only, baseline replay at
  3 bps, no candidate run, nothing written to the lab) printed exactly four baseline tables, split
  by dev year. Each was chosen because it is a setup dimension none of the holdout-opened
  candidates used:
  1. family x direction (4 groups);
  2. D-line x 4h trend (3 groups);
  3. Nested x distance to the nearest confirmed 1h swing level ahead, bands < 1R, 1-2R,
     none or >= 2R (3 groups; the losers report already shows this level for all trades);
  4. Nested x timeframe x direction (6 groups).
  That is **4 tables, 16 groups**. No limit-entry replay was run, no candidate was scored, no
  threshold was varied. The baseline numbers of a skip group are close to its dev effect, so the
  dev result below is not a fair test either; the holdout is.
- **What the tables showed** (baseline net R, year 1 / year 2):

| Group | Trades | Net R | Year 1 | Year 2 |
|---|---|---|---|---|
| Nested, 1h level ahead < 1R | 332 | -19.6 | -21.2 | +1.6 |
| Nested, 1h level ahead 1-2R | 53 | -12.8 | -3.6 | -9.2 |
| Nested, 1h level < 2R (the two above) | 385 | -32.4 | -24.8 | -7.6 |
| Nested, no 1h level or >= 2R | 262 | +16.5 | -2.4 | +18.9 |
| Nested long / short | 366 / 281 | -21.8 / +6.0 | -26.6 / -0.5 | +4.8 / +6.6 |
| D-line long / short | 58 / 86 | +6.7 / +13.4 | +4.1 / +2.6 | +2.6 / +10.8 |
| D-line with / against the 4h trend | 81 / 62 | +0.9 / +15.3 | -4.3 / +7.3 | +5.3 / +8.1 |
| Nested 15m long / short | 143 / 120 | -10.9 / +11.5 | -15.7 / -8.8 | +4.8 / +20.3 |
| Nested 30m long / short | 146 / 97 | -8.8 / -10.5 | -8.9 / -2.2 | +0.0 / -8.2 |
| Nested 1h long / short | 77 / 64 | -2.1 / +4.9 | -2.1 / +10.5 | -0.0 / -5.6 |

- **The one group with a setup reason that lost in both years** without touching an opened
  filter: Nested trades with a 1h swing level in their way inside 2R. (Nested 30m shorts also
  lost in both years, but that is part of the Nested 30m skip already opened on the holdout.)
  Direction does not separate: Nested longs made money in year 2, D-line with the trend in
  year 2, so a direction or D-line trend skip cannot be better in both years.

## The candidate

| Candidate (hash) | Rule (fixed) | Reason |
|---|---|---|
| `limit-opposing-1h-level-2r` (`b12cac70ec1c`) | `limit_entry` (signal close, until signal expiry, Nested) + `filters.min_opposing_level_r = {tf: 1h, min_r: 2.0}` | A Nested trade whose path to its targets is blocked by a confirmed 1h swing level within 2R lost in both dev years (-24.8R / -7.6R on 385 trades); with no such level the same setups made +16.5R. TP2 and TP3 of the baseline sit at about 1.7R and 2.3R (excursion report), so a level inside 2R stands between the entry and the targets that pay. |

Known limits, written before the run:

- **The filter cannot be scoped to Nested** (`min_opposing_level_r` has no family field), so it
  also removes D-line trades with a 1h level within 2R. The D-line split by level was **not**
  looked at. D-line made +20.1R on dev; the filter may cost part of it.
- **The 2R edge comes from the band edges of the table** (< 1R, 1-2R, >= 2R, chosen before the
  numbers were read; the losers report used the same edges). No other threshold was looked at and
  none will be run.
- **Different setting of an option already tested.** `filter-opposing-level-1r` (4h level, 1R)
  ran on dev v1 and v2 and failed (v2: +0.028R per trade, 1 of 2 years). Tonight's rule reads the
  1h chart and a 2R distance, on top of the limit entry. The reason is the 1h-level table above,
  not the earlier result.
- **The filter reads the level against the market entry stored on the trade**, not the limit
  fill; the two are close (the limit is at the signal close).
- Rough dev expectation, not a score: the limit entry alone gave +17.4R; removing Nested trades
  worth -32.4R on the baseline adds about that much, minus whatever D-line loses. It may land
  near the bar or under it.

## Slots 2 and 3, left unused

- Every other group in the four tables either made money in one of the two years (so a skip
  cannot be better in both), or is part of a filter already opened on the holdout (Nested 30m).
- Hours of the day: windows were closed on 12 Dec (another window would be a sweep).
- Entry distance past the break: the 6 Dec report found far entries are not the bad ones.
- A second threshold or timeframe of tonight's filter would be a sweep of the same idea.

## Rules for the run

The candidate runs once on dev. If it passes dev, it runs once on the holdout, unchanged. The
holdout data is built only after a dev pass, in a new folder; only counts and fingerprints are
printed. Nothing is tuned after a result.
