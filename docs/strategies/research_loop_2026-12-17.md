# Nightly research loop, 17 Dec 2026: no candidate tonight

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

- **No owner ideas tonight.** The export held 0 ideas.
- **No candidate was tested.** All three slots were left unused. Nothing ran on dev or on the
  holdout.
- **Why:** I looked at 5 tables (14 groups) on angles the 15 and 16 Dec reports did not tabulate,
  fixed and pushed before any number was read. Two small D-line groups lose money in both dev years
  (−6.8R and −9.4R). Both are far below the 22.1R a skip needs, and the current schema cannot skip
  either one on its own.

## What was run

- **Pre-registration first:** `research/lab/PREREG_setups_on_limit_2026-12-17.md`, commit
  `154cc02d`, pushed before the data was built. The outcome was added below it afterwards.
- **Data:** dev v2 rebuilt from the public archive. The build printed the registered fingerprint
  `ceb1939b66e6` (791 trades). The companion step `build_entry.py --set dev` printed the
  registered fingerprints: entry detail `0482c9fc6b34`, refused `6f09cac1c2ff`. Config
  `70c8b0e23495`. The holdout was not built or opened.
- **Harness:** unchanged. Lab tests: 219 passed, 1 skipped. `export_web.py` ran and changed
  nothing. No new leaderboard rows.

## What I looked at

Base: the Nested limit entry at the signal price (+21.7R on dev, as on 12–16 Dec). Year 1 =
Nov 2023–Oct 2024, year 2 = Nov 2024–Oct 2025. Each table was printed once.

| Table | Group | Trades | Year 1 | Year 2 | Total |
|---|---|---|---|---|---|
| D-line by stop distance | 1–2% | 50 | −9.0 | +5.8 | −3.2 |
| | 2–3% | 51 | +16.4 | +13.6 | +30.1 |
| | **≥ 3%** | 43 | **−0.7** | **−6.1** | −6.8 |
| D-line by 4h trend strength (ATR from EMA-50; + = with the trade) | ≤ −1 | 41 | +11.5 | +13.2 | +24.7 |
| | **−1 to 0** | 21 | **−4.2** | **−5.2** | −9.4 |
| | 0 to +1 | 29 | −3.7 | +0.6 | −3.1 |
| | > +1 | 52 | −0.7 | +4.7 | +4.0 |
| Nested 15m by session (UTC) | 00–07 | 90 | +5.2 | +10.0 | +15.2 |
| | 08–15 | 75 | −17.6 | +9.2 | −8.4 |
| | 16–23 | 98 | −12.0 | +12.2 | +0.3 |
| Nested 15m by daily trend | with | 177 | −22.6 | +21.1 | −1.5 |
| | against | 79 | −2.3 | +9.9 | +7.7 |
| Within 24h after a loss on the same coin | yes | 173 | −0.9 | +8.2 | +7.4 |
| | no | 618 | −13.5 | +27.8 | +14.3 |

(The D-line "< 1%" bin was empty; 1 D-line trade and 7 Nested 15m trades had no trend value.)

What it says, in plain words:

- **D-line with a wide stop (≥ 3%)** loses a little in both years. It is too small, and it
  overlaps "stops over 4%", which has already been judged on the holdout. The stop filter also
  acts on every family, so it cannot skip D-line alone.
- **D-line trades slightly against the 4h trend** lose in both years, but only 21 trades and
  −9.4R. D-line trades *strongly* against the trend are its best group (+24.7R). There is no key
  for trend strength, and a cut this narrow looks like noise.
- **Nested 15m session and daily trend:** every group made money in year 2.
- **Right after a loss on the same coin:** these trades do no worse than the rest. There is no
  sign of a "revenge setup" problem to filter.

## Per coin, BTC and ETH first

There is no candidate, so there is no per-coin effect. For the two groups that lost in both
years, BTC and ETH had: D-line stop ≥ 3%: BTC −1.2R, ETH +1.1R; D-line −1 to 0 ATR: BTC −2.6R,
ETH −1.1R. The limit-entry base per coin is unchanged from 15 Dec (BTC +16.5R, ETH +11.5R,
TAO +20.7R, ZEC −10.2R, HYPE −16.8R).

## Multiple testing

- **Tonight:** 14 groups looked at; 0 dev trials and 0 holdout trials.
- **In total:** 72 dev trials (46 on dev v2) and 4 holdout trials, 3 of which passed.

## What to decide

This is the third night in a row with nothing fair to test on dev v2. The questions from 15 Dec
are still open:

1. Build a v3 trade set (fresh locked data)?
2. Pause the nightly dev search until then?
3. Decide on the 14 Dec family switch for the 1h-level filter.
