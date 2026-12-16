# Pre-registration, nightly loop 15 Dec 2026: no candidate registered

Written, committed and pushed before any candidate run. Research only. **Tonight no candidate is
registered and nothing is run on dev or on the holdout.** This file records why, so the choice is
part of the record.

## Set-up

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  printed the registered fingerprint. Companion files rebuilt with `build_entry.py --set dev`:
  entry detail `0482c9fc6b34`, refused `6f09cac1c2ff` (both the registered fingerprints).
  Config `70c8b0e23495`, unchanged.
- Owner ideas from the app: none (export: 0 ideas, 0 waiting). No idea links or outcomes.
- N = min(5, max(3, 0)) = 3. **All three slots left unused.**
- No harness change. Lab tests: 219 passed, 1 skipped.
- Bar (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all 791 slots (+39.6R) and
  better in both dev years.

## The holdout is partly spent

The holdout v2 (`481647ac3bc4`) has been opened four times (12 Dec `limit-skip-zec-hype`; 13 Dec
`limit-skip-30m-n1h-trend`, `limit-skip-n3-vol-top-quartile`, `limit-skip-n3-stop-over-4pct`).
No refinement of their filters may be registered: no coin skip, no Nested 30m skip, no 4h-trend
rule on Nested 1h, no stage N3 skip, no volatility cut, no stop-distance cut. The 14 Dec 1h-level
filter (dev fail) is not retried at another distance, and its Nested-only version needs a harness
change that is not allowed tonight.

## What was looked at (declared in the script before any number was read)

One scratch script outside the repo (dev only, nothing written to the lab) replayed the
leaderboard's `nested-limit-signal-close` rule at 3 bps, the base every candidate would sit on
(+21.7R on 791 trades, against the baseline's +4.2R), and printed exactly **five tables, 26
groups**, split by dev year. No candidate was scored and no threshold was varied.

| Table | Groups |
|---|---|
| T1 family x direction | 4 |
| T2 Nested stage x timeframe | 9 |
| T3 family x 6h UTC block | 8 |
| T4 D-line x 4h trend | 3 |
| T5 Nested 15m x direction | 2 |

What a skip rule on top of the limit entry needs: the limit entry gives +17.4R of the +39.6R, so
the skipped trades must lose at least **22.1R** net, and the skip must not make either year worse
than the baseline.

Net R on the limit-entry base, year 1 / year 2:

| Group | Trades | Year 1 | Year 2 | Total | Usable? |
|---|---|---|---|---|---|
| Nested N3 15m | 48 | -6.9 | -3.5 | -10.4 | no: stage N3 is opened on the holdout |
| Nested N3 30m | 24 | -1.9 | -8.0 | -9.9 | no: N3 and 30m both opened |
| Nested 18-23h UTC | 155 | -19.3 | +8.0 | -11.3 | no: made money in year 2; 11R, not 22R |
| Nested long | 366 | -21.1 | +12.7 | -8.4 | no: year 2 positive; a direction skip also hits D-line long (+6.7) |
| Nested 06-11h UTC | 164 | -6.9 | +2.7 | -4.2 | no: year 2 positive, small |
| Nested 15m long | 143 | -13.9 | +9.0 | -4.8 | no: year 2 positive |
| Nested N2 15m | 207 | -16.4 | +29.1 | +12.6 | no: made money |
| Nested N2 1h | 124 | +9.3 | -9.1 | +0.2 | no |
| Nested N2 30m | 209 | -3.0 | +1.1 | -1.9 | no: 30m opened |
| D-line with the 4h trend | 81 | -4.3 | +5.3 | +0.9 | no: year 2 positive |
| D-line against the 4h trend | 62 | +7.3 | +8.1 | +15.3 | no: made money |
| D-line by 6h block | 31-42 each | | | -0.1 to +12.1 | no: none lost overall |

All other groups made money overall.

- **Only two groups lost in both years**, Nested N3 15m and N3 30m. Both are inside the stage-N3
  skip already judged on the holdout.
- **No single group outside the opened filters loses 22.1R.** The largest, Nested 18-23h, loses
  11.3R and made money in year 2. A deny-hours rule cannot be scoped to Nested, and the D-line
  trades in the same hours made +5.1R. Hours windows were also closed on 12 Dec.
- **Pairs were not scored.** The largest unopened losing groups together (Nested 18-23h, Nested
  long, Nested 06-11h) still fall short of 22.1R once the D-line trades a hours or direction
  rule also removes are counted. Scoring pairs to find one that clears the bar would repeat the
  13 Dec data-mining. That is not done tonight.
- **No entry option is left with a reason from the data.** The limit price is fixed at the signal
  close (`schema.LIMIT_PRICES`), and entry options do not combine with it. Entry-distance skip
  0.5R, retest 0.5R/4 candles and planned reward against the next level are on the leaderboard.
  The 6 Dec report found far entries are not the losing ones, so another distance has no reason.
- **Exit and target tweaks** are deprioritized by the brief and largely exhausted (section 5 of
  the brief). The losers report shows 331 of 497 losers (67%) never reach 0.75R. They are wrong from the
  start, and no exit change fixes that.

## Rules

Nothing is run tonight. If a later night registers a candidate, it needs its own
pre-registration. The tables above are now known, so a filter read from them is not a fair dev
test either.
