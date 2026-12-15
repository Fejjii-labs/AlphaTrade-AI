# Nightly research loop, 13 Dec 2026: which Nested setups to take, on top of the limit entry

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

Tonight tested three ways of choosing which Nested setups to take, each on top of the Nested
resting limit entry. All three passed the dev bar. Two passed the locked holdout. One failed it.

- **`limit-skip-30m-n1h-trend` is the result to look at, especially for BTC and ETH.** The rule:
  - Nested enters with the resting limit at the signal price;
  - Nested 30m setups are not taken;
  - Nested 1h is taken only when it agrees with the 4h trend, the rule Nested 15m already follows
    live.

  On the holdout (2020 to 2023-10, data the dev choice never saw), it gained **+29.1R on BTC and
  +31.1R on ETH**, and only +2.9R on ZEC. Every holdout year improved: +21.6R, +17.3R, +16.0R and
  +8.3R.
- **`limit-skip-n3-vol-top-quartile` also passed.** The rule: no Nested N3 setups, and no trades
  when 1h volatility is in its top quarter. The gain was spread evenly over BTC, ETH and ZEC. It
  removes 40% of the trades.
- **`limit-skip-n3-stop-over-4pct` failed the holdout.** Its 4% stop cut was read from the dev
  data. Out of sample it gained nothing in 2020 or 2023, and it cost D-line.
- **Read this carefully.**
  - On the holdout years the strategy still loses money with either passing rule: -173R becomes
    about -110R on 980 trades. The rules make a losing period lose less. They do not make 2020 to
    2023 profitable.
  - The three rules were picked from 78 filter pairs scored on dev, so their dev passes were
    expected. Only the holdout numbers are a fair test.

## What was run

- **Pre-registration.** Written, committed and pushed before any run:
  `research/lab/PREREG_setups_on_limit_2026-12-13.md`, commit `b9d4868b` on
  `claude/research-loop-2026-12-13`.
- **Data.**
  - Dev v2 was rebuilt from the public archive and printed the registered fingerprint
    `ceb1939b66e6` (791 trades). Its companion files matched (`0482c9fc6b34`, `6f09cac1c2ff`).
  - The holdout was built in a separate folder only after the dev passes. It matched every
    registered fingerprint: set `481647ac3bc4` (980 trades), entry detail `86271704a271`, refused
    `9471904bc3e1`. Only counts and fingerprints were printed.
  - Config `70c8b0e23495` is unchanged.
- **Ideas from the app.** None tonight (the export held 0). Nothing went into `idea_links.json` or
  `idea_outcomes.json`.
- **Harness.** Not changed. The lab tests pass (219 passed, 1 skipped).
- **Slots.** N = 3, all used. Each dev-passer ran once on the holdout.
- **Pass rules (fixed).**
  - Dev, at 3 bps: at least +0.05R per trade, and better in both years.
  - Holdout: at least +0.05R per trade, the interval above zero, and better in at least 3 of the 4
    periods.

## The holdout is partly spent

On 12 Dec the holdout was opened once, for `limit-skip-zec-hype`. Anything built from that result
can no longer be judged fairly on it. So tonight no coin filter was pre-registered, and no
refinement of the ZEC/HYPE skip. None of the three rules names a coin.

A risk was written down before the runs: on dev, most of each rule's gain fell on ZEC and HYPE, so a
rule could have been a ZEC skip in disguise. On the holdout this did not happen for the two passing
rules. The 30m/trend rule gained almost nothing on ZEC (+2.9R), and the volatility rule gained
about the same on each coin.

## How the three were chosen

- On top of the limit entry (+17.4R on dev), a skip rule must remove trades that lose at least
  22.2R to reach the bar. No single setup group without a coin name loses that much. The closest
  were Nested N3 (-16.8R) and Nested 30m (-11.9R).
- So 12 setup filters and their 66 pairs were scored on dev. A skip rule's dev result can be worked
  out exactly before the run: a skipped trade counts 0R. The three pairs below are the ones with a
  reason in the setup itself.
- Settings that differ from earlier tests, and why:
  - **N3 only, not N3 and later.** N4 and later made money.
  - **Volatility cut at 75, not 67.** The 67 to 75 band was not the losing part.
  - **Stop cut at 4%, not 3%.** Nested trades with a 3 to 4% stop made money. This was the weakest
    reason of the three, and it is the rule that failed.

| Candidate | Rule |
|---|---|
| `limit-skip-n3-vol-top-quartile` | Limit entry for Nested + skip Nested N3 + skip when 1h volatility is above its 75th percentile of the past month (or unknown) |
| `limit-skip-n3-stop-over-4pct` | Limit entry for Nested + skip Nested N3 + skip stops more than 4% away |
| `limit-skip-30m-n1h-trend` | Limit entry for Nested + skip Nested 30m + Nested 1h only with the 4h trend |

## Results

Difference = candidate minus baseline, in R per trade over all trades, with the 95% interval.
All numbers are at 3 bps slippage.

### Dev v2 (791 trades; baseline +4.2R)

| Candidate | Difference | Net R change | Year 1 / Year 2 | Trades | Worst drawdown | Dev bar |
|---|---|---|---|---|---|---|
| `limit-skip-n3-vol-top-quartile` | +0.058 [-0.003, +0.118] | +45.6R | +28.8 / +16.9 | 791 -> 449 | 37.5R -> 18.7R | pass |
| `limit-skip-n3-stop-over-4pct` | +0.055 [+0.012, +0.097] | +43.4R | +16.4 / +27.0 | 791 -> 612 | 37.5R -> 22.8R | pass |
| `limit-skip-30m-n1h-trend` | +0.050 [-0.005, +0.106] | +39.8R | +17.4 / +22.5 | 791 -> 503 | 37.5R -> 22.3R | pass (on the bar) |

### Holdout v2 (980 trades; baseline -173.4R), run once each

| Candidate | Difference | Net R | 2020 | 2021 | 2022 | 2023-01..10 | Worst drawdown | Holdout bar |
|---|---|---|---|---|---|---|---|---|
| `limit-skip-n3-vol-top-quartile` | +0.065 [+0.013, +0.116] | -173.4 -> -110.1 | +7.1 | +21.1 | +24.0 | +11.1 | 174.2R -> 123.7R | **pass** |
| `limit-skip-n3-stop-over-4pct` | +0.035 [-0.005, +0.074] | -173.4 -> -139.6 | -7.4 | +20.9 | +20.5 | -0.1 | 174.2R -> 141.3R | fail |
| `limit-skip-30m-n1h-trend` | +0.064 [+0.018, +0.111] | -173.4 -> -110.2 | +21.6 | +17.3 | +16.0 | +8.3 | 174.2R -> 118.0R | **pass** |

Across slippage on the holdout, the two passing rules gain:

| Candidate | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| `limit-skip-30m-n1h-trend` | +0.048 | +0.064 | +0.075 |
| `limit-skip-n3-vol-top-quartile` | +0.047 | +0.065 | +0.076 |

Part of each gain is the limit entry's fee saving.

## Per coin, BTC and ETH first

Net R change against the baseline. HYPE and TAO have no holdout trades.

| Coin | Dev baseline (trades) | Vol rule, dev | Vol rule, holdout | Stop rule, dev | Stop rule, holdout | 30m/trend rule, dev | 30m/trend rule, holdout |
|---|---|---|---|---|---|---|---|
| **BTC** | +12.2 (130) | +12.6 | **+22.9** | +13.9 | +24.3 | -3.2 | **+29.1** |
| **ETH** | +4.8 (169) | -1.1 | **+19.4** | +1.0 | +6.8 | +0.9 | **+31.1** |
| TAO | +18.2 (218) | -4.7 | - | -0.8 | - | +9.5 | - |
| ZEC | -12.5 (218) | +26.6 | +21.0 | +17.0 | +2.7 | +20.5 | +2.9 |
| HYPE | -18.6 (56) | +12.3 | - | +12.3 | - | +12.1 | - |

Holdout baselines: BTC -62.1R (263 trades), ETH -68.6R (381), ZEC -42.9R (336).

For BTC and ETH:

- **The 30m/trend rule.** On the holdout it lifted BTC from -0.236 to -0.125R per trade and ETH
  from -0.180 to -0.098R per trade.
  - On dev it cost BTC 3.2R and was flat on ETH. The two data sets disagree on BTC, so this is not
    settled.
  - About +8R per coin of the holdout gain comes from the limit entry itself (12 Dec). The rest is
    from not taking Nested 30m and counter-trend Nested 1h.
- **The volatility rule** helped BTC on both data sets. It helped ETH only on the holdout.
- **The far-stop rule** helped BTC on both data sets and failed overall.
- **BTC and ETH still lose money on 2020 to 2023 with every rule tested tonight.**

## What it tells us

1. **Nested 30m is the weakest setup.**
   - On dev it lost in both years.
   - On the holdout, skipping it alone gained +40.5R.
   - In the 8 Dec anatomy report (18 coins, 3 years) it lost money after fees.
2. **The 4h-trend rule that Nested 15m uses live also helped Nested 1h out of sample** (+10.2R on
   the holdout, with the limit entry). On 8 Dec it failed when D-line and Nested 30m were included
   too. Leaving D-line alone seems to matter.
3. **The two passing rules share the limit entry.** They should not be stacked without a new pre-registration
   and a new holdout. The holdout is now used four times, and anything built from tonight's
   results cannot be judged on it fairly.
4. **Thresholds read from dev bands do not travel.** The 4% stop cut failed. The 3% cut failed on
   8 Dec. Far-stop rules should stop here.

## What to decide (questions for you)

1. **Nested 30m on the demo.** Should Nested 30m be switched off, and Nested 1h be traded only with
   the 4h trend? On the holdout this helped BTC and ETH in every year. On dev it was flat for them.
   A demo run alongside the limit entry flag would show it on live fills.
2. **Which lead to follow.** The 30m/trend rule and the 12 Dec ZEC/HYPE skip both passed, and they
   act on different trades. Combining them would need fresh out-of-sample data. The current
   holdout is spent for it. An option: a later, never-read period such as Nov 2025 onwards, once
   you approve building it as a new locked set.
3. **The losing holdout years.** No rule tested so far makes 2020 to 2023 profitable. That remains
   the bigger question.

## Multiple testing

- Three new dev trials tonight and three holdout trials. In total: 71 dev trials (55 distinct
  candidates, 45 on dev v2) and 4 holdout trials, 3 of which passed.
- With 4 holdout trials, about 0.10 false passes are expected by luck alone. Three passes is well
  above that.
- But the three passing candidates all include the limit entry, so they are not independent.
- Tonight's rules were picked from 78 pairs on dev. That makes the dev numbers meaningless as
  evidence. The holdout numbers were not looked at in advance.
