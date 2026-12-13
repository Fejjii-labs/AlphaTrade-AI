# Pre-registration, nightly loop 12 Dec 2026: setup filters on top of the Nested limit entry

Written, committed and pushed before any candidate run. Research only.

## Set-up

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  printed the registered fingerprint. Config `70c8b0e23495`. Holdout v2 `481647ac3bc4` stays
  locked; it is run only for a candidate that passes dev, once.
- Owner ideas from the app: none (export: 0 ideas, 0 waiting). No idea links or outcomes.
- N = min(5, max(3, 0)) = 3. Two slots used, one left unused (below).
- No harness change. Both candidates use `limit_entry`, so the companion files are rebuilt
  (`build_entry.py --set dev` must print entry detail `0482c9fc6b34`, refused `6f09cac1c2ff`).
- Bar (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all 791 slots and better
  in both dev years.

## Why these two

The baseline breakdown read tonight (baseline replay only, no candidate run) repeats the 7 Dec
finding: no single setup group the harness can filter (coin, stage, timeframe, direction, hour,
4h trend, volatility) loses the ~40R a skip filter needs. A skip gains exactly the net R it
removes, so a filter alone that is known to fall short is not worth a trial.

What changed since 7 Dec: the Nested resting limit entry at the signal close (8 Dec,
`nested-limit-signal-close`, +0.022R per trade, interval above zero, better on every coin and
every Nested timeframe) is now being built for the demo (commit `9b16526`, flag off). The useful
question for setup selection is therefore whether a filter adds enough on top of that entry.
The limit is a cost effect on almost every Nested trade; a setup filter removes whole trades.
They act on different things, so their effects should roughly add.

Both filters below were chosen from dev v2 numbers. Dev is the place for that; the holdout is the
confirmation. Their expected gains are estimates (filter part exact from the baseline, limit part
scaled from the 8 Dec per-coin table), not results.

| # | Candidate | Rule (fixed) | Reason from the data | Expected |
|---|---|---|---|---|
| 1 | `limit-skip-zec-hype` (`b752ab954d01`) | `limit_entry` (signal close, until signal expiry, Nested) + `skip.symbols = [ZECUSDT, HYPEUSDT]` | ZEC and HYPE are the only coins negative on both set versions (v2: -12.5R and -18.6R); skipping them gave +31.1R on 7 Dec, +15.8 / +15.2 by year. The limit gave +13.3R on BTC, ETH and TAO on 8 Dec. | about +44R, +0.056R per trade, both years better |
| 2 | `limit-quiet-hours-22-06` (`2e6c3977d927`) | `limit_entry` as above + `filters.hours_utc.deny = [22, 23, 0, 1, 2, 3, 4, 5, 6]` | Time of day. Signals from 22:00 to 06:59 UTC (US close to London open) lost 26.5R on 291 trades, in both years (-20.6 / -5.8). The window was read from the hour table (hours 5, 6, 22 and 23 are the worst four); this is the caveat. | about +36R, +0.045R per trade: near the bar, more likely a fail |

Per coin, BTC and ETH first, from the baseline breakdown: candidate 1 leaves BTC and ETH trades
as they are (only the limit acts there). Candidate 2 removes BTC trades that made +4.4R and ETH
trades that lost 6.9R.

## Holdout note

The holdout holds BTC, ETH and ZEC (2020 to 2023-10). Candidate 1 would skip every ZEC trade
there and has no HYPE to skip. If either passes dev it is run once on the holdout, unchanged.

## Slot 3 left unused, and why

- Stage: skipping N3 and later (6 Dec, +14.3R) adds about +29R with the limit, under the bar,
  and costs ETH 8.5R; year 2 only +1.6R.
- Timeframe: skipping Nested 30m (6 Dec, +19.3R) adds about +29R with the limit, under the bar.
- Direction: Nested longs lost 21.8R but made +4.8R in year 2, so skipping them cannot be better
  in both years. 4h trend on more Nested timeframes failed on 8 Dec and is on the do-not-repeat
  list.
- Weekday: Monday and Wednesday lost in both years, but the schema has no weekday key.
- Coin-only rules for BTC and ETH: they already make +17.0R on 299 trades; skipping TAO (+18.2R)
  would cost R. No BTC/ETH-specific group loses enough to filter.
- Every item on tonight's do-not-repeat list is left alone; no target or exit option is used.
