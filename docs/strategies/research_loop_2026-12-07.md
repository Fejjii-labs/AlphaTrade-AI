# Nightly research loop, 7 Dec 2026: skip the two losing coins

Research only. No production code, setting or env value changed. No BloFin, Render or Telegram
call. Network: `git` and the public candle archive (`data.binance.vision`) only.

## Pre-registration (committed and pushed before any run)

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive; the build
  printed the registered fingerprint. Config `70c8b0e23495`. Holdout v2 `481647ac3bc4` stays
  locked; it is run only for a candidate that passes dev, once.
- Owner ideas tonight: none (export: 0 ideas, 0 skipped after a changed confirmation), so N = 3.
  No harness change. No entry/target option is used, so the companion files were not built.
- Bar (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all 791 slots and better in
  both dev years. A skip filter gains exactly the net R of the trades it removes, so it needs
  a group of trades that lost about 40R together.

### Baseline breakdown used (dev v2, 3 bps, net R, year 1 / year 2)

Read before choosing (the baseline replay only; no candidate was run):

| Group | Trades | Net R | Year 1 / Year 2 |
|---|---|---|---|
| Long / short | 424 / 367 | -15.2 / +19.4 | long -22.6 / +7.4 |
| Nested long | 366 | -21.8 | -26.6 / +4.8 |
| Nested 15m / 30m / 1h | 263 / 243 / 141 | +0.7 / -19.3 / +2.8 | 30m -11.1 / -8.2 |
| Nested N2 / N3 / N4+ | 540 / 85 / 22 | -1.5 / -20.1 / +5.8 | N3 -12.1 / -8.0 |
| ZEC (all) | 218 | -12.5 | -15.9 / +3.4 (Nested -12.6 / -2.0) |
| HYPE (all) | 56 | -18.6 | no trades / -18.6 |
| 4h trend against the trade (lab EMA-50 reading) | 193 | +8.3 | -4.5 / +12.8 |
| Hour blocks 00-05 / 06-11 / 12-17 / 18-23 | about 200 each | +4.5 / -3.8 / +14.1 / -10.6 | |

### Candidate

| # | Candidate | Rule (fixed) | Reason |
|---|---|---|---|
| 1 | `skip-coins-zec-hype` (`7609d57d2ac9`) | `skip.symbols = [ZECUSDT, HYPEUSDT]` | The only coins negative on both trade-set versions (v1: ZEC -0.110, HYPE -0.302 R per trade; v2: -0.057, -0.332), reported before tonight (`trade_set_v2_dev.md`). It is a "which coins to trade" question the 6 Dec loop left open. |

Expected from the breakdown: about +31R over 791 slots, roughly +0.039R per trade, better in
both years. That is **below the +0.05R bar, so it is expected to fail dev**. It is run so the
coin question has a scored row on the leaderboard, not because it is expected to pass. If it
passes anyway, the holdout run tests ZEC only (the holdout holds no HYPE trades).

### Slots 2 and 3 left unused, and why

- Every setup group the harness can filter (stage, timeframe, direction, hour, 4h trend,
  volatility, nearest level ahead) loses at most about 20R on dev v2, and a skip filter's result
  is that arithmetic. Running more of them would add trials whose outcome is already known.
- Combining the two 6 Dec leads (skip 30m or N3+) gives about +22R, +0.028R per trade, with only
  +1.7R in year 2: a combination chosen after seeing both results, and still short.
- Nested long setups lost 21.8R but made +4.8R in year 2, so skipping them cannot be better in
  both years. The 4h-trend filter would remove trades that made +8.3R. Hour windows would be
  picked from the dev numbers (a sweep). Weekday rules have no schema key.
- Already failed on v2 and not repeated: runner and stop-after-TP1 variants, TP2 gap 0.3R,
  entry-distance skip 0.5R, retest entry 0.5R/4 candles, next-level planned reward. The 6 Dec
  entry report found stretched entries better than average, so no new entry-distance setting
  has a reason from the data.
- Stored Day review findings and the weekly loss review live in the app database; this loop does
  not read a database, so they were not used.

## Short answer

**The one candidate failed dev, as expected. The holdout was not run; it stays locked and unread.**

## Results (dev v2, 3 bps)

Difference = candidate minus baseline, R per trade over all 791 trades, 95% interval.

| Candidate | Difference | Year 1 / Year 2 (net R) | Trades | Losers skipped | Winners skipped | Max drawdown | Dev bar |
|---|---|---|---|---|---|---|---|
| `skip-coins-zec-hype` | +0.039 [-0.018, +0.096] | +15.8 / +15.2 | 791 -> 517 | 185 (+187.7R) | 89 (-156.6R) | 37.5R -> 24.3R | fail (too small) |

By coin: HYPE +18.6R (56 trades), ZEC +12.5R (218 trades); BTC, ETH and TAO unchanged. By
timeframe the whole gain is in 30m (+30.7R); 15m +0.4R, 1h 0.0R. Across slippage: +0.030 at
0 bps, +0.045 at 5 bps.

## What it tells us

- **Skipping ZEC and HYPE is the best setup-selection result on dev v2 so far, and it still does
  not reach the bar.** It is better in both years and cuts the worst drawdown by a third, but
  it removes 35% of the trades for +31R, and every interval includes zero.
- **The losing pocket is narrow: ZEC and HYPE on Nested 30m.** That matches the 6 Dec readings
  (skip-30m and skip-N3+ also gained mostly on ZEC and HYPE). Narrowing the rule to that pocket
  now would be choosing it from the dev numbers; it is not pre-registered and was not run.
- **HYPE cannot be judged with this set:** it has no trades in the first dev year and none in
  the holdout. A HYPE decision needs live demo data.
- **The broader point stands:** with a near-zero baseline (+4.2R on 791 trades), no filter the
  harness can express finds the ~40R of losers it needs. The next useful step is not another
  filter on this set but more data (live demo trades, or a new set version), or an exit or entry
  mechanism the harness cannot yet express.

## Next

- No rerun with other coin lists (that would be a sweep).
- Owner decision, if any: whether to pause ZEC and HYPE on the demo. This result alone does
  not support it as a rule.

Trials: dev 51 (35 distinct candidates; 25 on dev v2), holdout 0.
