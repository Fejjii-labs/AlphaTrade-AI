# Pre-registration, nightly loop 13 Dec 2026: two-part setup filters on top of the Nested limit entry

Written, committed and pushed before any candidate run. Research only.

## Set-up

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  printed the registered fingerprint. Companion files rebuilt: entry detail `0482c9fc6b34`,
  refused `6f09cac1c2ff` (both the registered ones). Config `70c8b0e23495`.
- Owner ideas from the app: none (export: 0 ideas, 0 waiting). No idea links or outcomes.
- N = min(5, max(3, 0)) = 3. All three slots used.
- No harness change.
- Bar (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all 791 slots (+39.6R) and
  better in both dev years.

## The holdout is partly spent

The holdout v2 (`481647ac3bc4`) was opened once, on 12 Dec, for `limit-skip-zec-hype`. Anything
derived from that result can no longer be judged fairly on it. So tonight:

- no coin filter, and no refinement of the ZEC/HYPE skip, is pre-registered;
- none of the three candidates below names a coin.

Caveat, written before any run: on dev, most of each candidate's gain falls on ZEC and HYPE (see the
table). The filters were not chosen per coin, but they partly act as an indirect ZEC/HYPE filter. If
one passes dev, its holdout result must be read with that in mind: the holdout holds BTC, ETH and
ZEC, and ZEC lost there with the live rules.

## How the three were chosen (the selection is part of the record)

- Baseline and limit-entry-only replays on dev were read per trade (scratch script, dev only, no
  candidate run, nothing written to the lab). For a skip filter the candidate's result is exact:
  a skipped trade counts 0 R, so the gain equals the limit-entry R the filter removes.
- The limit entry alone gives +17.4R. To reach +39.6R, the filter must remove trades that lose at
  least 22.2R with the limit entry. No single group without a coin name does that (the closest:
  Nested N3, -16.8R; Nested 30m, -11.9R).
- 12 setup filters and their 66 pairs (78 combinations) were then scored on dev. Only a few pairs
  clear the bar. The three below are the ones with a reason in the setup itself. So the dev numbers
  of tonight's candidates are near-certain by construction and flattered by that search. **The
  holdout is the only real test.**

| # | Candidate (hash) | Rule (fixed) | Reason | Dev estimate (exact for filters) |
|---|---|---|---|---|
| 1 | `limit-skip-n3-vol-top-quartile` (`010769fc052b`) | `limit_entry` (signal close, until signal expiry, Nested) + `skip.stages = [N3]` + `filters.vol_pct = {min 0, max 75}` (unknown volatility = skip, as the harness does) | N3 is the only Nested stage that lost in both dev years (-10.7 / -6.1R with the limit entry), while N4 and later made +7.4R. The 1h volatility top quarter lost overall. | +45.6R, +0.058R per trade, years +28.8 / +16.9; 456 trades |
| 2 | `limit-skip-n3-stop-over-4pct` (`36851d8da85e`) | `limit_entry` as above + `skip.stages = [N3]` + `filters.max_stop_pct = 4` | N3 as above. Stops beyond 4%: in 1% bands, Nested trades with a 3-4% stop made +11.6R and those with 4-5% lost 13.0R. | +43.4R, +0.055R per trade, years +16.4 / +27.0; 619 trades |
| 3 | `limit-skip-30m-n1h-trend` (`9e8ac66d6751`) | `limit_entry` as above + `skip.timeframes = [30m]` + `filters.trend_4h = {families [nested], timeframes [1h]}` | Nested 30m is the only Nested timeframe that lost in both dev years. Nested 1h is then taken only with the 4h trend, the rule Nested 15m already follows live. | +39.8R, +0.050R per trade (on the bar), years +17.4 / +22.5; 509 trades |

Per coin, BTC and ETH first (estimated net R change against the baseline):

| Candidate | BTC | ETH | TAO | ZEC | HYPE |
|---|---|---|---|---|---|
| 1 | +12.6 | -1.1 | -4.7 | +26.6 | +12.3 |
| 2 | +13.9 | +1.0 | -0.8 | +17.0 | +12.3 |
| 3 | -3.2 | +0.9 | +9.5 | +20.5 | +12.1 |

## Different settings of options already tested, and why

- **Skip stage N3 alone** (tested: N3 and N4+ together, `skip-stage-n3-plus`). N4 and later made
  +5.8R on the baseline and +7.4R with the limit entry. Skipping them was a cost.
- **`vol_pct` max 75** (tested: max 67, `filter-vol-max-67`, one year better). The 67-75 band was
  not the losing part. Only the top quarter is removed.
- **`max_stop_pct` 4** (tested: 3, `skip-stop-over-3pct`). The 3-4% Nested band made money, and the
  3% rule removed it. A cut at 4.5% (where the live leverage buffer starts refusing at 10x) gives
  only +37.6R on dev, under the bar. 4 was read from the 1% bands, so the threshold itself is
  fitted. This is the weakest reason of the three.
- **4h trend on Nested 1h** (tested: Nested 30m, Nested 1h and D-line together, which failed).
  Tonight D-line is left alone, and Nested 30m is skipped instead of filtered.

## Rules for the runs

Each candidate runs once on dev. A candidate that passes dev runs once on the holdout, unchanged.
The holdout data is built only after a dev pass, in a new folder; only counts and fingerprints are
printed. Nothing is tuned after a result.
