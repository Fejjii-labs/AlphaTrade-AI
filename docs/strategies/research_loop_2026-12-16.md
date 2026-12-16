# Nightly research loop, 16 Dec 2026: no candidate tonight

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

- **No owner ideas tonight.** The export held 0 ideas.
- **No candidate was tested.** All three slots were left unused. Nothing ran on dev or on the
  holdout.
- **Why:** I looked at 4 tables (13 groups), fixed before reading any number. Only two groups lose
  money in both dev years: Nested 30m and stage N3. Both are already judged on the holdout, and
  neither loses the 22.1R a skip needs to clear the bar.
- This confirms the 15 Dec finding: on dev v2 there is no setup skip left that the lab can express
  and that has not already been judged on the holdout.

## What was run

- **Pre-registration first:** `research/lab/PREREG_setups_on_limit_2026-12-16.md`, commit
  `3a25d031`, pushed before any number was read. The outcome was added below it afterwards.
- **Data:** dev v2 rebuilt from the public archive. The build printed the registered fingerprint
  `ceb1939b66e6` (791 trades). The companion step `build_entry.py --set dev` printed the
  registered fingerprints: entry detail `0482c9fc6b34`, refused `6f09cac1c2ff`. The holdout was
  not built or opened.
- **Harness:** unchanged. The lab tests pass (1 skipped). `export_web.py` ran and changed nothing.
  No new leaderboard rows.

## What I looked at

Each table is a dimension a candidate can actually skip as a whole with the current schema,
across all families together. Base: the Nested limit entry at the signal price (+21.7R on dev).

| Group | Trades | Year 1 | Year 2 | Total |
|---|---|---|---|---|
| Long | 424 | -17.0 | +15.3 | -1.7 |
| Short | 367 | +2.6 | +20.7 | +23.4 |
| 15m | 263 | -24.4 | +31.4 | +7.1 |
| **30m** (Nested only) | 243 | **-5.7** | **-6.2** | -11.9 |
| 1h (Nested + D-line) | 285 | +15.7 | +10.8 | +26.5 |
| Stage N2 | 540 | -10.2 | +21.1 | +10.9 |
| **Stage N3** | 85 | **-10.7** | **-6.1** | -16.8 |
| Stage N4+ | 22 | -0.2 | +7.6 | +7.4 |
| D-line | 144 | +6.7 | +13.3 | +20.1 |
| 00-05 UTC | 195 | +2.8 | +7.7 | +10.5 |
| 06-11 UTC | 206 | -9.7 | +8.6 | -1.2 |
| 12-17 UTC | 204 | +1.9 | +16.6 | +18.5 |
| 18-23 UTC | 186 | -9.2 | +3.1 | -6.2 |

- **One slip:** I first printed the same tables on the plain baseline by mistake. The script had
  not attached the companion file the limit entry needs. That print showed the same two groups
  losing in both years. I then printed the tables once on the declared base. Nothing else was
  looked at.
- Every other group made money in at least one year, so skipping it cannot improve both years.

## Per coin, BTC and ETH first

There is no candidate, so there is no per-coin effect. The limit-entry base is the same as in the
15 Dec report:

| Coin | Trades | Net R |
|---|---|---|
| BTC | 130 | +16.5 |
| ETH | 169 | +11.5 |
| TAO | 218 | +20.7 |
| ZEC | 218 | -10.2 |
| HYPE | 56 | -16.8 |

## Multiple testing

- **Tonight:** 13 groups looked at; 0 dev trials and 0 holdout trials.
- **In total:** 72 dev trials (46 on dev v2) and 4 holdout trials, 3 of which passed.

## What to decide

The questions from 15 Dec are still open:

1. Build a v3 trade set?
2. Pause the nightly dev search until then? Tonight adds one more night with nothing new to test
   on dev v2.
3. Decide on the 14 Dec family switch for the 1h-level filter.
