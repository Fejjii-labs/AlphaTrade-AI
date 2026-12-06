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

## Results

(Filled in after the runs.)
