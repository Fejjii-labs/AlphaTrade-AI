# D-line baseline corrected to live, stop-after-TP1 variants re-tested (5 Dec 2026)

**Short answer.** The lab's D-line baseline now exits the way the live bot does: the stop does not
move after TP1. Against that corrected baseline none of the five stop-after-TP1 variants passed
the dev bar, so the locked holdout was not opened. On D-line all five are now slightly worse than
the live exits (on 4 Dec four of them looked better only because the old baseline moved to
break-even, and break-even costs D-line money). The owner request stays unanswered by these
rules: on D-line, 53 of 159 trades that reached TP1 still end net negative with the live exits.

Owner decision (Sofien, 5 Dec 2026). Pre-registration:
`research/lab/PREREG_dline_baseline_retest_2026-12-05.md`, committed and pushed before the baseline
change and before any run. Research only: no production code, setting or env value was changed.

## 1. What the live D-line exits are

Read from the code on `main` (commit `19741207`) with the staging settings read on 5 Dec. Paths
are under `backend/src/app/`.

| | Live rule | Where |
|---|---|---|
| Who manages the exits | One bot-side manager handles every demo "ladder" plan (several targets or a runner), D-line included. `GOVERNED_DEMO_LADDER_FAMILIES=nested` only decides which families get the *Nested/SFP stepped ladder built*; it does not route D-line elsewhere. D-line always carries its own ladder and is refused without partial exits. | `services/governed_blofin_demo.py:2562-2568`, `:2656-2660`, `:1034-1056`, `:1127-1149`; `services/partial_exits/paper_terms.py:59-64` |
| Leg sizes | TP1 15%, TP2 50%, TP3 20%, runner 15%. Without a TP3 level: TP1 15%, TP2 70%, runner 15%. | `strategy_brain/dline/live.py:85-88`, `:352-360`, `:395`; `services/automated_paper_loop.py:1802-1819` |
| TP1 | Halfway from the entry (trigger candle close) to the structure extreme (the start of the line). | `strategy_brain/dline/live.py:84`, `:344` |
| TP2 | The structure extreme. Reward to TP2 must be at least 2x the risk, checked again at the order book. | `strategy_brain/dline/live.py:333`, `:90`, `:342`; `services/governed_blofin_demo.py:1309-1315` |
| TP3 | The latest swing of the next chart up that lies beyond TP2; merged into TP2 when there is none. | `strategy_brain/dline/live.py:348-360` |
| Stop | One tick beyond the structure low (lowest low from the line start to the trigger). | `strategy_brain/dline/live.py:83`, `:489`, `:507` |
| Stop after TP1 | **No move.** The break-even move exists in the manager but is switched by `GOVERNED_DEMO_LADDER_BREAKEVEN`, which is `false` and is passed for every ladder. | `services/governed_blofin_demo.py:2701-2707`; `services/partial_exits/demo.py:782-794`; `services/partial_exits/position.py:216-239`; `core/config.py:381-383` |
| Stop after TP2 | No move. Only two things can move a stop: the break-even above (off) and the runner trail below. | `services/partial_exits/demo.py:782-831` |
| Runner | Once the last target has filled (TP3, or TP2 when merged), the remaining 15% trails the lowest low (long) or highest high (short) of the last 5 closed trigger candles. It never loosens. Before the last target the trail does nothing. | `services/partial_exits/demo.py:795-809`; `services/partial_exits/runner.py:54-75`; `services/partial_exits/paper_terms.py:113-115`; `strategy_brain/dline/live.py:89`; `services/automated_paper_loop.py:1814-1818` |
| Order types | Targets rest on BloFin as reduce-only limits (`GOVERNED_DEMO_LADDER_RESTING_TARGETS=true`); one whole-position backup stop rests at the bot's stop (`GOVERNED_DEMO_LADDER_BACKUP_STOP=true`). | `core/config.py:369-376`; `services/partial_exits/demo.py:32-50` |
| Entry filters | 1h only; stop at least 1.5% of the entry away, else `dline_stop_too_close_for_fees`. | `services/governed_blofin_demo.py:1146-1148`, `:1316-1321`; `core/config.py:343-348` |

Live evidence matches: the D-line 1h TAO short of 4 Dec filled TP1 (15%) at 05:57 UTC and no stop
move followed.

Small-size detail (not modelled in the lab): when a leg is below the exchange minimum it merges
into the next leg, and a too-small runner merges into the last target
(`services/partial_exits/ladder.py:151-186`).

## 2. Lab baseline against live: every difference found

**D-line**

| # | Difference | Status |
|---|---|---|
| 1 | The lab moved the stop to break-even (entry plus round-trip fees) after TP1. Live does not. | **Fixed** (config version 2). |
| 2 | Live refuses a D-line trade whose stop is closer than 1.5% of the entry. The dev set has no such filter: 179 of its 379 D-line trades are closer. | **Not fixed**: it is in the trade set, which must stay `ef7c37ad19a1`. Sensitivity reading in section 6. |
| 3 | The dev set applied "one position per coin" with the old exits. With no break-even 16 D-line trades start while an earlier one on the same coin is still open (together -7.2R). | Not fixed (same reason). Counted. |
| 4 | Leg sizes, TP1/TP2/TP3 prices, the 5-candle runner after the last target, limit fills at targets, the 2x reward check, 1h only. | Match. |

**Nested** (believed to match)

| # | Difference | Status |
|---|---|---|
| 5 | Break-even off, TP1 0.75R 15%, first-level TP2 50% / TP3 20% (TP2 70% without a TP3), 15% runner trailing 5 candles. | **Confirmed, matches** (`services/automated_paper_loop.py:1646-1692`, `:2020-2031`; `services/governed_blofin_demo.py:1258-1267`). The config now pins break-even off for Nested too; no number changed. |
| 6 | Live takes Nested 15m only with the 4h trend (`GOVERNED_DEMO_NESTED_HTF_TREND_TIMEFRAMES=15m`, `services/governed_blofin_demo.py:1092-1125`). The dev set has no such filter: 175 of its 416 Nested 15m trades are against the trend or unknown. | Not fixed (trade set). Sensitivity reading in section 6. |
| 7 | The higher-chart swings used for Nested TP2/TP3: live builds the 4x chart from the last 256 trigger candles it reads, about 64 higher candles (`strategy_brain/assembly.py:92-103`, `services/automated_paper_loop.py:1604-1642`); the dev set looked back 120 higher candles. A rough re-computation says about 181 of the 749 Nested ladders would have a different TP2 or TP3 with the shorter look-back. Found after the pre-registration. | Not fixed: the ladders are stored in the trade set. For the owner to decide whether the set should be rebuilt. |

Not a lab difference, but worth knowing: the D-line detector's own book-keeping for a second
attempt on the same line still assumes break-even after TP1 (`strategy_brain/dline/live.py:422-430`).
The lab uses the same detector, so the signals are the same.

## 3. What changed in the lab

- `research/lab/config.json` version 1 -> 2 (SHA-256 `841c1e7f54cd` -> `21aa7b93c4b2`). New block
  `baseline_rules`: D-line `be_after_tp1: false`, Nested `be_after_tp1: false` (unchanged
  behaviour). It overrides the break-even flag stored on each trade.
- The trade set is untouched (dev `ef7c37ad19a1`, 1,128 trades: 749 Nested, 379 D-line). The pass
  rule, periods and slippage are untouched. Candidate files and candidate hashes are unchanged.
- The 26 earlier leaderboard rows and all earlier result files are untouched; they are the record
  under the old config. New result files have their own names, so nothing was overwritten. A test
  pins this.
- Check before the runs: with the old config, this data folder and the changed code reproduce the
  stored 4 Dec result of V1 exactly.

**New baseline against old baseline** (dev, 3 bps; Nested is identical):

| D-line, 379 trades | Old (break-even after TP1) | New (as live) |
|---|---|---|
| R per trade [95%] | -0.008 [-0.176, +0.160] | **+0.050** [-0.142, +0.243] |
| Net R | -3.2 | +19.1 |
| Trades that reached TP1 and ended net negative | 0 of 159 | **53 of 159** (-38.0R together) |

Paired difference, new minus old: +0.059R per D-line trade [-0.032, +0.149], +22.3R in total. 95
trades changed: 31 better, 64 worse. In plain words: break-even saved 64 trades a small loss and
cost 31 trades a large gain; the interval includes zero, so this is a lean, not a proof. All
trades together: -0.034 -> -0.014R per trade (-38.3R -> -16.0R).

## 4. Re-test: R per trade for each variant (dev, 3 bps, 95% interval)

Baseline: all -0.014 [-0.103, +0.075]; Nested -0.047 [-0.140, +0.046]; D-line +0.050
[-0.142, +0.243].

| Variant | All (1,128) | Nested (749) | D-line (379) | Difference vs baseline, all | Dev bar |
|---|---|---|---|---|---|
| V1 stop to -0.5R after TP1 | -0.030 [-0.113, +0.054] | -0.064 [-0.150, +0.022] | +0.039 [-0.143, +0.220] | -0.015 [-0.047, +0.016] | fail, 0 of 2 periods better |
| V2 break-even once a candle closes beyond TP1 | -0.050 [-0.131, +0.031] | -0.079 [-0.160, +0.003] | +0.006 [-0.173, +0.184] | -0.036 [-0.073, +0.001] | fail, 0 of 2 |
| V3 break-even after TP2 | -0.020 [-0.108, +0.069] | -0.047 [-0.139, +0.045] | +0.035 [-0.154, +0.224] | -0.005 [-0.017, +0.007] | fail, 0 of 2 |
| V4 TP1 30%, then stop to -0.5R | -0.010 [-0.085, +0.064] | -0.030 [-0.103, +0.042] | +0.028 [-0.142, +0.199] | +0.004 [-0.037, +0.044] | fail, 1 of 2 |
| V5 close the rest if no TP2 within 12 candles | -0.076 [-0.152, +0.001] | -0.107 [-0.185, -0.029] | -0.013 [-0.179, +0.154] | -0.061 [-0.102, -0.021] | fail, 0 of 2 |

Paired difference vs the baseline by family (per trade, 95%):

| Variant | Nested | D-line | D-line on 4 Dec (old baseline) |
|---|---|---|---|
| V1 | -0.017 [-0.054, +0.020] | -0.012 [-0.072, +0.048] | +0.047 |
| V2 | -0.032 [-0.076, +0.012] | -0.045 [-0.112, +0.023] | +0.014 |
| V3 | -0.000 [-0.013, +0.013] | -0.016 [-0.040, +0.009] | +0.043 |
| V4 | +0.017 [-0.035, +0.069] | -0.022 [-0.084, +0.040] | +0.037 |
| V5 | -0.060 [-0.105, -0.016] | -0.063 [-0.145, +0.018] | -0.026 |

The Nested numbers are the same as on 4 Dec, as they must be. The pass rule needs +0.05R per trade
over all trades and a gain in both periods.

## 5. Winners turned losers, and winners cut short

Of the trades that reached TP1 **in the baseline**, how many end net negative (baseline -> variant):

| Variant | All (593) | Nested (434) | D-line (159) |
|---|---|---|---|
| V1 | 196 -> 240 | 143 -> 180 | 53 -> 60 |
| V2 | 196 -> 83 | 143 -> 56 | 53 -> 27 |
| V3 | 196 -> 196 | 143 -> 143 | 53 -> 53 |
| V4 | 196 -> 171 | 143 -> 138 | 53 -> 33 |
| V5 | 196 -> 125 | 143 -> 96 | 53 -> 29 |

Baseline trades that reached TP2 or TP3 and were closed earlier by the variant (count of the
baseline's TP2/TP3 trades, and what that cost):

| Variant | All (of 397) | Nested (of 291) | D-line (of 106) |
|---|---|---|---|
| V1 | 52, -109.5R | 42, -80.4R | 10, -29.1R |
| V2 | 100, -161.8R | 81, -116.4R | 19, -45.4R |
| V3 | 23, -26.6R | 16, -15.4R | 7, -11.2R |
| V4 | 108, -168.3R | 98, -140.9R | 10, -27.4R |
| V5 | 164, -197.7R | 127, -133.9R | 37, -63.8R |

Reading it for D-line: V2 halves the "reached TP1, ended negative" count (53 -> 27) but stops 19
trades that went on to TP2 or TP3, which costs 45R against the 21R it saves. V1 makes more TP1
trades end negative (smaller losses, but more of them). V3 changes almost nothing. V4 takes more
at TP1 and so fewer TP1 trades end negative, but it earns less on the winners. V5 closes slow
winners.

## 6. Did anything pass?

**No.** All five fail the dev bar against the corrected baseline, so the holdout was not run
(holdout trials so far: 0). The lab has now looked at these five candidates twice on the same dev
data, which is one more reason to treat any small positive number above as noise.

Sensitivity reading, report only (no pass rule): on the 774 trades the two missing live entry
filters would take (200 D-line with the stop at least 1.5% away, 574 Nested), the baseline is
+0.044R per trade [-0.059, +0.148]: D-line +0.186 [-0.069, +0.440], Nested -0.005. The variants
rank the same way there: V1 -0.028, V2 -0.050, V3 -0.003, V4 -0.009, V5 -0.077R per trade against
the baseline; none is positive. Full tables: `research/lab/results/stop_after_tp1_dev_extra_v2.md`.

## 7. Could not reconcile / open points for the owner

1. Differences 2, 6 and 7 above are in the trade set. Matching live on them needs a rebuilt set
   (new fingerprint, new baseline numbers, and the candidates on the leaderboard would no longer
   be comparable). Not done: the instruction was to keep `ef7c37ad19a1`.
2. The live strategy's stored D-line parameters cannot be read from the repository. The lab uses
   the code defaults (15/50/20/15, TP1 halfway, 5-candle runner). If the staging strategy record
   overrides any of them, that is a further difference. UNKNOWN.
3. The code asks for *at least* 256 trigger candles for Nested; whether the market source ever
   returns more is not visible from the code. The repo's own Day review simulator uses exactly 256.
4. The Research page lists each re-tested candidate twice (4 Dec and 5 Dec rows, same name). The
   page does not say which baseline a row used. Not changed here (no app code in this PR).

## Limits

Binance candles stand in for BloFin prices; funding is an estimate; one-minute bars decide the
order inside a minute (stop first). Dev data only: 2023-11 to 2025-10, five coins.
