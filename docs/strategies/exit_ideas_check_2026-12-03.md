# Four Nested runner / exit ideas: a pre-registered check (2026-12-03)

Research only. No production code, setting, env value or deploy was changed, and nothing called
BloFin, Render or Telegram. Branch `claude/research-loop-2026-12-03`. The pre-registration
(`research/lab/PREREG_exit_ideas_2026-12-03.md`, commit `bb56570`) was pushed before any code change
or run. The runs followed it with **no deviations**. One fact the pre-registration did not foresee is
explained under idea A.

## The question

Can the Nested exits keep more of the big moves? The owner chose four ideas (3 Dec). Each was tested
against the harness baseline, which is now the live setting: break-even **off**, TP1 0.75R 15%,
TP2 50%, TP3 20%, and a 15% runner that trails the last 5 closed candles after the last target.

| | Idea |
|---|---|
| A | Bigger runner: TP1 15% / TP2 35% / TP3 20% / runner 30%. On a ladder with only two targets: 15% / 55% / runner 30% |
| B | Volatility trail: after the last target the runner trails 3 x ATR(14) of the trigger chart from the best price since entry, never loosening |
| C | Extension exit: half of the runner closes at the 1.618 extension of the Nested impulse (the live `nested_extension_target` formula); the other half keeps the 5-candle trail |
| D | Time stop: after the last target, close the runner when no new best price has been made for 12 closed trigger candles |

## Answer in plain words

**No idea passed the dev bar, so none was run on the locked holdout.** None should go to the
live demo on this evidence.

- **A (bigger runner)** looks best on paper (+0.040 R per Nested trade), but **not because of the
  bigger runner**. The live pre-trade checks count an unpriced runner as zero reward. With a 30% runner
  they refuse **338 of the 749 Nested trades**. Those trades were mostly losers (−0.091 R each on
  average), so skipping them helps. On the 411 trades A still takes, the bigger runner itself makes
  **−0.003 R per trade** [−0.021, +0.015]: no effect. Its gain was also all in the first year
  (+0.094) and zero in the second (+0.000). So A is a hidden filter, not a better exit. If the bot
  went live with A, it would also stop taking almost half of its Nested signals.
- **B (3 x ATR trail)** changes every runner (251 trades) and lets them run further. TP2 trades
  peak at 3.57 R instead of 3.33 R. But it gives the extra back and keeps the same: 1.50 R in both.
  **+0.003 R per Nested trade**, about +2.4 R in two years.
- **C (half the runner at the 1.618 extension)**. The extension lies beyond the last target on
  172 runners and is reached on 64. Half of a 15% runner is 7.5% of the position, so it barely matters:
  **+0.001 R per Nested trade**.
- **D (12-candle time stop)** almost never acts (13 runners). The 5-candle trail nearly always
  closes a runner that has stopped making progress before 12 candles pass. **+0.001 R per Nested trade.**

This matches the earlier runner-rules check (`runner_rules_check_2026-12-03.md`). With a 15%
runner, **how** the runner is trailed or closed hardly changes the result. The give-back after TP2
(about 1.8 R per trade) is the price of letting the last 15% run, and no rule tested so far gets
it back without cutting winners.

## Setup

- Harness `research/lab`. The dev set was rebuilt from `data.binance.vision` candles with the README
  recipe and matched the recorded one exactly: **1,128 trades, SHA-256 `ef7c37ad19a1`** (749 Nested,
  379 D-line; entries 2023-11 to 2025-10). The archive server had no HYPE candles before 2025-05.
  The set still matched, so the recorded build had the same coverage.
- Costs: BloFin taker 0.06% per side, funding estimate, slippage judged at **3 bps**.
- **Nested only.** D-line trades replay unchanged. The pass rule averages over all 1,128 slots, so
  +0.05 per slot needs about +0.075 R per Nested trade.
- The schema could not express these ideas, so the harness was extended in a separate,
  clearly labelled commit (`4cf042f`). It adds runner fractions, `trail = atr`, `ext_half` and
  `time_stop`, with the fixed numbers in `replay.py`. It came with 15 unit tests, and all 17 earlier
  candidate hashes are unchanged. Idea C needs each Nested trade's impulse, which the trade set does
  not store. `research/lab/nested_ext.py` re-ran the bot's own `detect_nested` on the same 256-bar
  window at each signal. It reproduced all 749 signals (same stage and stop) and wrote the
  extension prices to `<data>/trades/nested_ext.json` (sha256 `48b0b23bb365`), outside the trade set.
- The trade sets, `config.json`, the pass rule and the earlier leaderboard rows were not touched.
  Four dev rows were appended.

## Results (dev, 3 bps)

R per trade with its 95% interval (mean ± 1.96 standard errors). "Diff" = idea minus baseline,
paired on the same trades.

| | R/trade, all 1,128 slots | R/trade, 749 Nested | diff/slot all | diff/trade Nested | PASS dev |
|---|---|---|---|---|---|
| Baseline | −0.034 [−0.117, +0.050] | −0.047 [−0.140, +0.046] | | | |
| A bigger runner | −0.008 [−0.084, +0.068] | −0.007 [−0.084, +0.070] | +0.026 [−0.012, +0.064] | +0.040 [−0.017, +0.097] | no |
| B 3x ATR trail | −0.032 [−0.116, +0.052] | −0.044 [−0.137, +0.050] | +0.002 [−0.002, +0.006] | +0.003 [−0.003, +0.010] | no |
| C extension | −0.033 [−0.117, +0.050] | −0.046 [−0.139, +0.047] | +0.001 [−0.001, +0.002] | +0.001 [−0.001, +0.003] | no |
| D time stop | −0.033 [−0.117, +0.050] | −0.046 [−0.139, +0.047] | +0.000 [+0.000, +0.001] | +0.001 [+0.000, +0.001] | no |

All four were better than the baseline in both years, but all were below the +0.05 bar. Only
D's interval is above zero, and its gain is +0.5 R over two years.

### By period (Nested diff per trade)

| | 2023-11..2024-10 (313) | 2024-11..2025-10 (436) |
|---|---|---|
| A | +0.094 [+0.01, +0.18] | +0.000 [−0.07, +0.07] |
| B | +0.003 [−0.01, +0.01] | +0.003 [−0.01, +0.01] |
| C | +0.001 [−0.00, +0.00] | +0.002 [−0.00, +0.00] |
| D | +0.001 [+0.00, +0.00] | +0.000 [−0.00, +0.00] |

### By coin (Nested diff per trade)

| | BTC (113) | ETH (164) | HYPE (53) | TAO (217) | ZEC (202) |
|---|---|---|---|---|---|
| A | +0.029 | +0.102 | +0.034 | +0.000 | +0.039 |
| B | −0.007 | +0.012 | −0.001 | −0.001 | +0.007 |
| C | +0.002 | −0.005 | +0.003 | +0.004 | +0.003 |
| D | +0.001 | +0.001 | +0.000 | +0.001 | +0.000 |

No coin's interval for A excludes zero. Intervals are in `research/lab/results/exit_ideas_dev_extra.md`.

### Give-back on Nested trades that reached TP2

"Best" = best open profit while the trade was open, in R. "Give-back" = best minus the net R kept.

| | reached TP2 | best | kept | given back |
|---|---|---|---|---|
| Baseline | 291 | 3.33 | 1.50 | 1.83 |
| A | 155 | 3.73 | 1.66 | 2.07 |
| B | 291 | 3.57 | 1.50 | 2.07 |
| C | 291 | 3.33 | 1.50 | 1.83 |
| D | 291 | 3.32 | 1.50 | 1.83 |

A's TP2 group is smaller (it skipped trades), so its row is not comparable like-for-like.

### Big moves (best open profit >= 5R)

The fixed set is the **35** Nested trades that reached >= 5R in the baseline (average best 7.26 R).
Capture = their net R divided by their baseline best.

| | avg net R on the 35 | capture | trades reaching >= 5R in its own replay |
|---|---|---|---|
| Baseline | 2.34 | 32.3% | 35 |
| A | 2.32 | 32.0% | 28 (A skipped some) |
| B | 2.34 | 32.2% | 48 |
| C | 2.30 | 31.8% | 35 |
| D | 2.35 | 32.4% | 35 |

None of the ideas captures more of the big moves. The baseline keeps about a third of them. B lets
more trades reach 5R (48 vs 35), but the extra peaks are given back.

## Multiple testing

21 distinct candidates have now been tried on dev and 0 on the holdout. No holdout trial was used
tonight.

## Recommendation (rule fixed in the pre-registration)

Keep the current runner (15%, 5-candle trail, break-even off). Nothing passed dev, so nothing goes
to the live demo. The one dev lead is A, and it is a filter, not an exit. "Skip the Nested trades
whose ladder carries little priced reward" is a separate idea. It would need its own
pre-registration and a test as a filter (unproven; positive in one year only). Stop testing runner
trails and runner exits at a 15% runner. Five separate checks now show they move R per trade by
less than 0.005.

## Files

- Pre-registration: `research/lab/PREREG_exit_ideas_2026-12-03.md`
- Candidates: `research/lab/candidates/runner-{legs-bigger,atr-trail,ext-half,time-stop}.json`
- Harness reports: `research/lab/results/{10f88234172c,adf6f95a23cd,502d93187eba,a45187900081}_dev.md`
- Extra metrics: `research/lab/results/exit_ideas_dev_extra.md` (`exit_ideas_report.py`)
- Journal: `research/lab/JOURNAL.md`; leaderboard: `research/lab/leaderboard.csv`
