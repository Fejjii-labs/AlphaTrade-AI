# Nightly research loop, 6 Dec 2026: which setups to take

Research only. No production code, setting or env value changed. No BloFin, Render or Telegram
call. Network: `git` and the public candle archive (`data.binance.vision`) only.

## Pre-registration (committed and pushed before any run)

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  printed the registered fingerprint. Config `70c8b0e23495`. Holdout v2 `481647ac3bc4` stays
  locked; it is run only for a candidate that passes dev, once.
- Owner ideas tonight: none, so N = 3. No harness change.
- None of the three uses an entry or target option, so the companion files of the set are not
  needed and were not built.
- Bar (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all 791 slots and better in
  both dev years. A skip filter is credited only with the net R it removes, so to pass it must
  remove trades that lost about 40R between them. From the baseline breakdown below, none of
  the three is expected to get there; they are run because the brief asks for setup-selection
  ideas and each has its own reason, not because they are expected to pass.

Baseline breakdown used (dev v2, 3 bps, net R; first year / second year):

| Group | Trades | Net R | Year 1 / Year 2 |
|---|---|---|---|
| Nested stage N2 | 540 | -1.5 | -14.5 / +13.0 |
| Nested stage N3 | 85 | -20.1 | -12.1 / -8.0 |
| Nested stage N4+ | 22 | +5.8 | -0.6 / +6.4 |
| Nested 30m | 243 | -19.3 | -11.1 / -8.6 |
| High 1h volatility (losers_dev_v2) | 329 | -16.7 | not split |

| # | Candidate | Rule (fixed numbers) | Reason |
|---|---|---|---|
| 1 | `skip-stage-n3-plus` | `skip.stages = [N3, N4_PLUS]` | A third or later pullback comes late in a move. Stage N3 lost in both years. N4+ is included because the idea is "late stage", not "N3"; it is 22 trades. |
| 2 | `skip-tf-30m` | `skip.timeframes = [30m]` | The only timeframe negative on both set versions (v1 -0.054R, v2 -0.079R per trade), and in both dev years on v2. |
| 3 | `filter-vol-max-67` | `filters.vol_pct = {min 0, max 67}` (unknown = skip) | The high-volatility third lost 16.7R, the middle third made 20.5R. |

Not repeated (already failed on v2): runner and stop-after-TP1 rules, TP2 gap 0.3R, the 0.5R
entry-distance skip and retest, the next-level planned reward. Not chosen: skipping HYPE (no
trades in the first dev year, so it cannot be better in both years), weekday rules (no schema
key), hour windows (picking the worst hours from dev would be a sweep).

## Short answer

**None of the three passed dev. The holdout was not run; it stays locked and unread.**
All three made results slightly better, but by +0.018R to +0.024R per trade, less than half the
+0.05R bar, and every interval includes zero.

## Results (dev v2, 3 bps)

Difference = candidate minus baseline, R per trade over all 791 trades, 95% interval.

| Candidate | Difference | Year 1 / Year 2 (net R) | Trades | Losers skipped | Winners skipped | Max drawdown | Dev bar |
|---|---|---|---|---|---|---|---|
| `skip-stage-n3-plus` | +0.018 [-0.014, +0.050] | +12.7 / +1.6 | 791 -> 684 | 70 (+71.6R) | 37 (-57.3R) | 37.5R -> 26.4R | fail (too small) |
| `skip-tf-30m` | +0.024 [-0.026, +0.075] | +11.1 / +8.2 | 791 -> 548 | 154 (+157.5R) | 89 (-138.2R) | 37.5R -> 22.8R | fail (too small) |
| `filter-vol-max-67` | +0.018 [-0.043, +0.079] | +23.0 / -8.7 | 791 -> 451 | 217 (+216.0R) | 123 (-201.7R) | 37.5R -> 26.8R | fail (too small, one year worse) |

By coin (net R gained or lost):

| Candidate | BTC | ETH | ZEC | TAO | HYPE |
|---|---|---|---|---|---|
| `skip-stage-n3-plus` | +10.4 | -8.5 | +9.2 | -4.4 | +7.6 |
| `skip-tf-30m` | -7.7 | -5.3 | +20.4 | +1.6 | +10.3 |
| `filter-vol-max-67` | -0.2 | -8.1 | +17.5 | -3.4 | +8.5 |

## What it tells us

- **Late-stage Nested setups (N3 and later) are weak but small.** Skipping them removed almost
  twice as many losers as winners and cut the worst drawdown by a third, but the whole group is
  only 107 trades and 14R. The second year gained only 1.6R.
- **30m is the weakest timeframe, but the gain is two coins.** Better in both years, yet ZEC and
  HYPE give +30.7R while BTC and ETH lose 13R. It drops 31% of the trades for +19R.
- **A volatility cap is noise.** It throws away 43% of the trades, for a 14R net of two
  numbers above 200R, flips sign between years and costs D-line 6.8R.
- **Why filters struggle here:** the baseline is near zero (+4.2R on 791 trades), so a filter can
  only gain what the skipped trades lose in total. To reach the bar, a rule must find a group of
  trades that lost about 40R together. No single stage, timeframe or volatility group on dev v2
  is that bad; the worst ones lose about 20R. Entry selection alone, with the keys the harness
  has, does not look like the way to +0.05R on this set.

## Next

- Do not re-run these with other thresholds (that would be a sweep).
- The 30m and late-stage results both point at ZEC and HYPE Nested as the losing pocket; a
  per-coin rule cannot be judged on HYPE (no trades in the first dev year), and a ZEC-only skip
  would be chosen from tonight's numbers. An owner decision, if anything.

Trials: dev 50 (34 distinct candidates; 24 on dev v2), holdout 0.

Harness note (not fixed; agents do not edit tests or harness files): `research/lab/tests/test_entry_extension.py::test_the_planned_reward_check_is_the_live_one_at_the_lines_the_build_cites` fails, on `main` too, before tonight's files: `services/governed_blofin_demo.py:1688` no longer holds `planned_reward_risk(revised)`, so the live line `build_entry.py` cites has moved. It does not affect tonight's runs (no entry option used). The maintainer should update the citation.
