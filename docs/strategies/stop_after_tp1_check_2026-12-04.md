# Stop after TP1: five variants (4 Dec 2026) - NOT RUN

**Short answer: there are no results tonight.** The five variants are pre-registered, the lab can now
express all five, and the code that adds them is tested. None of them was run, because this session
did not have the market data the lab needs and tonight's rules did not allow downloading it.

Owner request (4 Dec): "I don't want a winning trade to turn into a losing trade."

## What happened

1. **Pre-registration first.** The five variants, with fixed numbers, how each one treats Nested
   and D-line, and every metric to report, are in
   `research/lab/PREREG_stop_after_tp1_2026-12-04.md`. It was committed and pushed before any code
   change.
2. **Lab extension (owner-authorised for tonight).** Three new stop rules and one ladder option were
   added to `research/lab/schema.py` and `research/lab/replay.py` in a separate commit labelled
   "HARNESS EXTENSION", with unit tests (`research/lab/tests/test_stop_after_tp1.py`). Checks:
   - every candidate already on the leaderboard keeps the same hash (existing test);
   - 1,200 random made-up trades replayed under every existing stop rule give exactly the same
     result before and after the change;
   - full lab test suite: 156 passed. Lint: clean.
3. **Candidates written** (`research/lab/candidates/`), plus a read-only metrics script
   (`research/lab/stop_after_tp1_report.py`) that computes the numbers you asked for (tested on
   made-up results).
4. **Runs: blocked.** The lab replays each trade on 1-minute Binance candles. That data folder lives
   outside the repository (`klines/`, `klines1m/`, `funding/`, `trades/`, dev set `ef7c37ad19a1`)
   and is rebuilt from `data.binance.vision` when a session needs it. This container had no copy, and
   tonight the only network use allowed was `git`. So no dev run, no holdout run and no leaderboard
   row. I did not run any approximation instead.

## The five variants (as registered)

| | Candidate (hash) | Rule |
|---|---|---|
| V1 | `stop-minus-half-after-tp1` (`18708def3f27`) | After TP1, stop to entry - 0.5R. Never loosened. |
| V2 | `stop-be-on-close-beyond-tp1` (`daba30bbfd27`) | After TP1, original stop stays until a trigger-chart candle (the TP1 candle or later) closes beyond TP1; then break-even plus fees from the next minute. |
| V3 | `stop-be-after-tp2` (`7304a45b2eae`) | Nothing after TP1; break-even plus fees once TP2 fills. |
| V4 | `tp1-30-minus-half` (`de16af02ff50`) | TP1 leg 30%, TP2 leg 15 points smaller (15/50/20/15 -> 30/35/20/15; two-target ladders 15/70/15 -> 30/55/15), and V1's -0.5R stop after TP1. The live pre-trade checks still apply; a refused trade counts as skipped. |
| V5 | `tp2-time-exit-12` (`387827137337`) | After TP1, if TP2 has not filled by the close of the 12th trigger candle after the TP1 candle, close the rest at the next candle's open. |

## One thing to know before reading the results

You asked for the comparison against the harness baseline with **break-even OFF, as live**. That is
true for **Nested** trades only. For **D-line** trades the harness baseline moves the stop to
break-even after TP1 (that is how the D-line baseline was built, and the baseline is not edited).
So on D-line:
- V1 to V4 **replace** that break-even with their own rule (V1 and V4 give the trade more room than
  the D-line baseline, down to -0.5R);
- V5 **keeps** the D-line break-even and only adds the time exit.

If D-line is in fact running with break-even OFF live, the D-line comparisons will need that read in.

## What to expect (earlier evidence only, not tonight's)

The closest earlier test, moving to break-even right after TP1 on all trades
(`stop-be-after-tp1`), was worse than the baseline on dev: -0.024 R per trade, interval -0.060 to
+0.011, worse in both periods. Not proven, but it suggests that tight protection right after TP1
cuts more winners than it saves losers. V1 to V5 are softer versions of that idea, which is what
they are meant to measure.

## Report for each variant

Not available: none was run. When a session with the data runs them, the harness report gives R per
trade with its interval, by period and by coin; `stop_after_tp1_report.py` adds, for all / Nested /
D-line: R per trade with its 95% interval, the winners-turned-losers count (reached TP1, ended net
negative) baseline vs variant, and the baseline TP2/TP3 trades the variant closed early with the R
that cost.

## How to run them (a session that has the data folder)

```bash
D=/path/outside/repo/lab-data   # built per research/lab/README.md (dev set sha ef7c37ad19a1)
for c in stop-minus-half-after-tp1 stop-be-on-close-beyond-tp1 stop-be-after-tp2 tp1-30-minus-half tp2-time-exit-12; do
  backend/.venv/bin/python -I research/lab/run.py --candidate research/lab/candidates/$c.json --set dev --data $D
done
backend/.venv/bin/python -I research/lab/stop_after_tp1_report.py --data $D   # extra metrics
# holdout: only for a variant whose dev line says PASS, once:
# backend/.venv/bin/python -I research/lab/run.py --candidate research/lab/candidates/<id>.json --set holdout --data $D
backend/.venv/bin/python -I research/lab/export_web.py
```

## Limits

Binance candles stand in for BloFin prices; funding is an estimate; the baseline exits are an
assumption about the live settings; 1-minute bars decide the order inside a minute (stop first).
With 26 candidates on dev, a single later holdout pass would be a lead for the live demo, not proof.


## Results (run 5 Dec 2026 ~06:55 UTC, in the parent session that had the data folder)

The overnight session could not run the candidates (no data folder, no network beyond git). The
parent session ran them unchanged on the same dev set (`ef7c37ad19a1`, 1,128 slots, fingerprint
checked by `run.py`), then `stop_after_tp1_report.py`. No candidate passed the dev bar (+0.05R per
trade and better in both periods), so the locked holdout was not run for any of them.

| Variant | diff vs baseline per trade (all) | dev bar |
|---|---|---|
| V1 stop to -0.5R after TP1 | +0.004R | fail |
| V2 break-even once a candle closes beyond TP1 | -0.016R | fail (0 of 2 periods better) |
| V3 break-even after TP2 | +0.014R | fail |
| V4 TP1 30%, then stop to -0.5R | +0.024R | fail |
| V5 close rest if no TP2 within 12 candles | -0.049R | fail (0 of 2 periods better) |

Plain words, Nested (where the live baseline matches the harness):
- Of 434 Nested trades that reached TP1, 143 still ended net negative today.
- V2 cuts that to 56 but stops out 81 trades that went on to TP2/TP3 (costing 116R), so it loses
  overall (-0.032R per trade).
- V4 is the only one slightly positive on Nested (+0.017R) and keeps 138 of those 143 losers; its
  main effect is booking more at TP1.
- V5 is clearly worse (-0.060R on Nested): it closes good trades that are just slow.

D-line caveat (important): the harness's D-line baseline keeps break-even after TP1 ON, but the live
bot's switch `GOVERNED_DEMO_LADDER_BREAKEVEN=false` applies to every ladder trade, so live D-line runs
with break-even OFF. The D-line rows above are therefore measured against a baseline that is not the
live one. Re-checking D-line against a break-even-OFF baseline needs a harness config change, which
the loop may not make on its own; it is flagged for the owner.

### Full metrics output

# Stop after TP1: extra dev metrics (3 bps, set `ef7c37ad19a1`)

Slots: 1128 (749 Nested, 379 D-line). Read-only; the pass rule is run.py's. Reached TP1 = at least one target filled in that replay; negative = net R < 0 after fees, funding and slippage.

| | scope | R/trade [95%] | net R | reached TP1 | of those net negative (R) |
|---|---|---|---|---|---|
| base | all | -0.034 [-0.117, +0.050] | -38.3 | 593 | 143 (-120.2) |
| base | nested | -0.047 [-0.140, +0.046] | -35.1 | 434 | 143 (-120.2) |
| base | dline | -0.008 [-0.176, +0.160] | -3.2 | 159 | 0 (+0.0) |
| V1 | all | -0.030 [-0.113, +0.054] | -33.5 | 593 | 240 (-92.0) |
| V1 | nested | -0.064 [-0.150, +0.022] | -48.1 | 434 | 180 (-75.0) |
| V1 | dline | +0.039 [-0.143, +0.220] | +14.7 | 159 | 60 (-17.0) |
| V2 | all | -0.050 [-0.131, +0.031] | -56.7 | 593 | 83 (-66.1) |
| V2 | nested | -0.079 [-0.160, +0.003] | -58.8 | 434 | 56 (-46.4) |
| V2 | dline | +0.006 [-0.173, +0.184] | +2.1 | 159 | 27 (-19.7) |
| V3 | all | -0.020 [-0.108, +0.069] | -22.0 | 593 | 196 (-158.1) |
| V3 | nested | -0.047 [-0.139, +0.045] | -35.2 | 434 | 143 (-120.2) |
| V3 | dline | +0.035 [-0.154, +0.224] | +13.2 | 159 | 53 (-38.0) |
| V4 | all | -0.010 [-0.085, +0.064] | -11.8 | 492 | 171 (-33.7) |
| V4 | nested | -0.030 [-0.103, +0.042] | -22.5 | 333 | 138 (-30.8) |
| V4 | dline | +0.028 [-0.142, +0.199] | +10.8 | 159 | 33 (-2.8) |
| V5 | all | -0.083 [-0.156, -0.009] | -93.4 | 593 | 96 (-57.6) |
| V5 | nested | -0.107 [-0.185, -0.029] | -80.4 | 434 | 96 (-57.6) |
| V5 | dline | -0.034 [-0.190, +0.121] | -13.1 | 159 | 0 (+0.0) |

## Versus the harness baseline

| Variant | scope | diff/trade [95%] | net | baseline TP1 trades: negative base -> variant | baseline TP2/TP3 trades closed early: n of N, cost R (mean) | acted |
|---|---|---|---|---|---|---|
| V1 | all | +0.004 [-0.029, +0.038] | +4.8 | 143 -> 240 of 593 | 42 of 372, -80.4 (-1.91) | changed 318, skipped 0, stopped after TP1 298 |
| V1 | nested | -0.017 [-0.054, +0.020] | -13.0 | 143 -> 180 of 434 | 42 of 291, -80.4 (-1.91) | changed 223, skipped 0, stopped after TP1 223 |
| V1 | dline | +0.047 [-0.021, +0.115] | +17.8 | 0 -> 60 of 159 | 0 of 81, +0.0 (+0.00) | changed 95, skipped 0, stopped after TP1 75 |
| V2 | all | -0.016 [-0.052, +0.019] | -18.5 | 143 -> 83 of 593 | 81 of 372, -116.4 (-1.44) | changed 240, skipped 0, stopped after TP1 338 |
| V2 | nested | -0.032 [-0.076, +0.012] | -23.7 | 143 -> 56 of 434 | 81 of 291, -116.4 (-1.44) | changed 200, skipped 0, stopped after TP1 255 |
| V2 | dline | +0.014 [-0.047, +0.075] | +5.3 | 0 -> 27 of 159 | 0 of 81, +0.0 (+0.00) | changed 40, skipped 0, stopped after TP1 83 |
| V3 | all | +0.014 [-0.016, +0.045] | +16.3 | 143 -> 196 of 593 | 16 of 372, -15.4 (-0.96) | changed 136, skipped 0, stopped after TP1 273 |
| V3 | nested | -0.000 [-0.013, +0.013] | -0.1 | 143 -> 143 of 434 | 16 of 291, -15.4 (-0.96) | changed 58, skipped 0, stopped after TP1 199 |
| V3 | dline | +0.043 [-0.043, +0.129] | +16.4 | 0 -> 53 of 159 | 0 of 81, +0.0 (+0.00) | changed 78, skipped 0, stopped after TP1 74 |
| V4 | all | +0.023 [-0.017, +0.064] | +26.5 | 143 -> 171 of 593 | 98 of 372, -140.9 (-1.44) | changed 668, skipped 176, stopped after TP1 248 |
| V4 | nested | +0.017 [-0.035, +0.069] | +12.6 | 143 -> 138 of 434 | 98 of 291, -140.9 (-1.44) | changed 509, skipped 176, stopped after TP1 173 |
| V4 | dline | +0.037 [-0.026, +0.099] | +13.9 | 0 -> 33 of 159 | 0 of 81, +0.0 (+0.00) | changed 159, skipped 0, stopped after TP1 75 |
| V5 | all | -0.049 [-0.084, -0.014] | -55.2 | 143 -> 96 of 593 | 146 of 372, -165.7 (-1.14) | changed 255, skipped 0, stopped after TP1 408 |
| V5 | nested | -0.060 [-0.105, -0.016] | -45.3 | 143 -> 96 of 434 | 127 of 291, -133.9 (-1.05) | changed 218, skipped 0, stopped after TP1 299 |
| V5 | dline | -0.026 [-0.082, +0.030] | -9.9 | 0 -> 0 of 159 | 19 of 81, -31.8 (-1.68) | changed 37, skipped 0, stopped after TP1 109 |

all: diff per trade by period [95%]:

| Variant | 2023-11..2024-10 | 2024-11..2025-10 |
|---|---|---|
| V1 | +0.006 [-0.04, +0.05] (n=482) | +0.003 [-0.04, +0.05] (n=646) |
| V2 | -0.012 [-0.07, +0.05] (n=482) | -0.019 [-0.06, +0.02] (n=646) |
| V3 | +0.010 [-0.04, +0.06] (n=482) | +0.018 [-0.02, +0.05] (n=646) |
| V4 | +0.030 [-0.03, +0.09] (n=482) | +0.018 [-0.04, +0.07] (n=646) |
| V5 | -0.057 [-0.11, -0.00] (n=482) | -0.043 [-0.09, +0.00] (n=646) |

nested: diff per trade by period [95%]:

| Variant | 2023-11..2024-10 | 2024-11..2025-10 |
|---|---|---|
| V1 | -0.001 [-0.06, +0.06] (n=313) | -0.029 [-0.08, +0.02] (n=436) |
| V2 | -0.034 [-0.10, +0.04] (n=313) | -0.030 [-0.09, +0.03] (n=436) |
| V3 | -0.015 [-0.04, +0.01] (n=313) | +0.011 [-0.00, +0.02] (n=436) |
| V4 | +0.051 [-0.03, +0.13] (n=313) | -0.008 [-0.08, +0.06] (n=436) |
| V5 | -0.063 [-0.13, +0.01] (n=313) | -0.059 [-0.12, -0.00] (n=436) |

dline: diff per trade by period [95%]:

| Variant | 2023-11..2024-10 | 2024-11..2025-10 |
|---|---|---|
| V1 | +0.018 [-0.07, +0.11] (n=169) | +0.071 [-0.03, +0.17] (n=210) |
| V2 | +0.029 [-0.09, +0.14] (n=169) | +0.002 [-0.06, +0.06] (n=210) |
| V3 | +0.056 [-0.08, +0.20] (n=169) | +0.033 [-0.08, +0.14] (n=210) |
| V4 | -0.008 [-0.09, +0.07] (n=169) | +0.073 [-0.02, +0.17] (n=210) |
| V5 | -0.048 [-0.12, +0.03] (n=169) | -0.009 [-0.09, +0.07] (n=210) |

all: diff per trade by coin [95%]:

| Variant | BTCUSDT | ETHUSDT | HYPEUSDT | TAOUSDT | ZECUSDT |
|---|---|---|---|---|---|
| V1 | -0.009 [-0.10, +0.08] (n=177) | -0.004 [-0.09, +0.08] (n=264) | -0.001 [-0.07, +0.07] (n=70) | -0.001 [-0.06, +0.06] (n=313) | +0.025 [-0.03, +0.08] (n=304) |
| V2 | -0.092 [-0.17, -0.02] (n=177) | -0.086 [-0.17, -0.01] (n=264) | +0.041 [-0.05, +0.13] (n=70) | +0.042 [-0.04, +0.13] (n=313) | +0.015 [-0.04, +0.07] (n=304) |
| V3 | +0.007 [-0.07, +0.08] (n=177) | -0.005 [-0.06, +0.05] (n=264) | -0.029 [-0.08, +0.02] (n=70) | +0.058 [-0.01, +0.12] (n=313) | +0.001 [-0.06, +0.06] (n=304) |
| V4 | +0.002 [-0.11, +0.11] (n=177) | -0.003 [-0.09, +0.08] (n=264) | +0.066 [-0.05, +0.18] (n=70) | +0.014 [-0.06, +0.09] (n=313) | +0.059 [-0.02, +0.13] (n=304) |
| V5 | -0.065 [-0.17, +0.04] (n=177) | -0.094 [-0.17, -0.02] (n=264) | +0.117 [-0.05, +0.29] (n=70) | -0.074 [-0.13, -0.02] (n=313) | -0.013 [-0.07, +0.05] (n=304) |

nested: diff per trade by coin [95%]:

| Variant | BTCUSDT | ETHUSDT | HYPEUSDT | TAOUSDT | ZECUSDT |
|---|---|---|---|---|---|
| V1 | -0.041 [-0.13, +0.05] (n=113) | -0.052 [-0.15, +0.04] (n=164) | +0.040 [-0.04, +0.12] (n=53) | -0.037 [-0.11, +0.04] (n=217) | +0.031 [-0.03, +0.09] (n=202) |
| V2 | -0.118 [-0.22, -0.01] (n=113) | -0.110 [-0.23, +0.01] (n=164) | +0.072 [-0.04, +0.18] (n=53) | -0.023 [-0.10, +0.06] (n=217) | +0.043 [-0.03, +0.11] (n=202) |
| V3 | -0.002 [-0.02, +0.02] (n=113) | -0.000 [-0.04, +0.04] (n=164) | +0.015 [-0.01, +0.03] (n=53) | -0.002 [-0.02, +0.02] (n=217) | -0.001 [-0.03, +0.03] (n=202) |
| V4 | -0.020 [-0.16, +0.12] (n=113) | -0.040 [-0.16, +0.08] (n=164) | +0.121 [-0.02, +0.27] (n=53) | -0.005 [-0.10, +0.10] (n=217) | +0.079 [-0.02, +0.17] (n=202) |
| V5 | -0.117 [-0.25, +0.02] (n=113) | -0.099 [-0.21, +0.01] (n=164) | +0.044 [-0.11, +0.19] (n=53) | -0.085 [-0.16, -0.01] (n=217) | +0.001 [-0.08, +0.08] (n=202) |

dline: diff per trade by coin [95%]:

| Variant | BTCUSDT | ETHUSDT | HYPEUSDT | TAOUSDT | ZECUSDT |
|---|---|---|---|---|---|
| V1 | +0.050 [-0.13, +0.23] (n=64) | +0.075 [-0.07, +0.22] (n=100) | -0.127 [-0.22, -0.03] (n=17) | +0.081 [-0.04, +0.20] (n=96) | +0.014 [-0.12, +0.15] (n=102) |
| V2 | -0.046 [-0.13, +0.04] (n=64) | -0.048 [-0.12, +0.03] (n=100) | -0.053 [-0.16, +0.05] (n=17) | +0.187 [-0.01, +0.39] (n=96) | -0.041 [-0.11, +0.03] (n=102) |
| V3 | +0.022 [-0.18, +0.23] (n=64) | -0.014 [-0.15, +0.12] (n=100) | -0.163 [-0.34, +0.01] (n=17) | +0.195 [-0.02, +0.41] (n=96) | +0.005 [-0.16, +0.17] (n=102) |
| V4 | +0.043 [-0.12, +0.21] (n=64) | +0.056 [-0.08, +0.19] (n=100) | -0.105 [-0.18, -0.03] (n=17) | +0.055 [-0.05, +0.16] (n=96) | +0.020 [-0.10, +0.14] (n=102) |
| V5 | +0.027 [-0.16, +0.21] (n=64) | -0.086 [-0.19, +0.02] (n=100) | +0.343 [-0.17, +0.85] (n=17) | -0.047 [-0.13, +0.03] (n=96) | -0.042 [-0.12, +0.04] (n=102) |

## Update, 5 Dec 2026: D-line re-checked against the live baseline

The D-line caveat above is resolved. The lab's D-line baseline was corrected to the live exits (no
stop move after TP1) and the five variants were re-run against it: none passed, and on D-line all
five are now slightly worse than the live exits. See
`docs/strategies/dline_baseline_retest_2026-12-05.md`. The numbers above stay as the record under
the old baseline (config `841c1e7f54cd`).
