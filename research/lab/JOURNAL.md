# Lab journal

One short entry per attempt, appended by the agent (never edited afterwards). Format:

```
## <UTC date> <candidate id> (<hash12>)
Hypothesis: <one sentence>
Dev: <diff per trade> R [<low>, <high>], periods better <n>/<m>, passed <yes/no>
Holdout: <not run | diff, interval, periods better, passed>
Note: <what it suggests; what to try or avoid next>
```

---
## 2026-12-03 filter-opposing-level-1r (e94b33edfcc4)
Hypothesis: see candidates/filter-opposing-level-1r.json
Dev: +0.023 R per trade [-0.036, +0.081], periods better 2/2, passed no; trades 1128->565, losers fixed 341, winners broken 222
Holdout: not run (did not pass dev)
Note: Positive in both periods but below the bar (+0.023R), interval spans zero. Skips 563 trades (341 losers, +363R avoided; 222 winners, -338R lost), halving the trade count. The 4h-level distance filter looks like the more promising lead, but unproven.

## 2026-12-03 filter-trend-4h (05caadabdea9)
Hypothesis: see candidates/filter-trend-4h.json
Dev: +0.018 R per trade [-0.036, +0.071], periods better 2/2, passed no; trades 1128->691, losers fixed 263, winners broken 174
Holdout: not run (did not pass dev)
Note: Positive in both periods but below the bar (+0.018R) and the interval spans zero. It skips 437 trades: 263 losers (+278R avoided) and 174 winners (-258R lost), so the gain is a small net of two large numbers.

## 2026-12-03 legs-front-loaded (bddc6984541b)
Hypothesis: see candidates/legs-front-loaded.json
Dev: -0.009 R per trade [-0.025, +0.008], periods better 0/2, passed no; trades 1128->1080, losers fixed 160, winners broken 348
Holdout: not run (did not pass dev)
Note: Slightly negative: banking more early does not help; the runner and TP3 legs carry the profit on winners.

## 2026-12-03 stop-be-after-tp1 (0a89840ffd74)
Hypothesis: see candidates/stop-be-after-tp1.json
Dev: -0.024 R per trade [-0.060, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 118
Holdout: not run (did not pass dev)
Note: Hurts: more winners broken than losers fixed; Nested's wide TP1 means price often comes back through entry after TP1 and the fee-padded break-even stops it. Avoid break-even rules tied to TP1 on Nested.

## 2026-12-03 stop-be-at-1r (68b9e220cc5e)
Hypothesis: see candidates/stop-be-at-1r.json
Dev: -0.041 R per trade [-0.086, +0.004], periods better 0/2, passed no; trades 1128->1128, losers fixed 139, winners broken 114
Holdout: not run (did not pass dev)
Note: Worst of the six: stopping at break-even after +1R cuts more winners than it saves. Do not try nearby x values (that would be a sweep).

## 2026-12-03 tp-swing-1h-bounded (51d3284f235c)
Hypothesis: see candidates/tp-swing-1h-bounded.json
Dev: +0.010 R per trade [-0.054, +0.075], periods better 1/2, passed no; trades 1128->866, losers fixed 214, winners broken 252
Holdout: not run (did not pass dev)
Note: Small positive, interval spans zero, better in only 1 of 2 periods. 262 trades are refused by the live checks when targets move closer (1128 to 866: 147 losers, 115 winners), so part of the gain is trade selection, not exits.

(Entries above are the six seed candidates, run by the maintainer to start the leaderboard. Holdout trials so far: 0.)

## 2026-12-03 stop-struct-swing-trade (434877d9e505) - S1, PREREG_structure_stops.md
Hypothesis: see candidates/stop-struct-swing-trade.json (break-even after TP1, then stop to the last trigger-timeframe swing formed during the trade, 0.1 ATR buffer, after each target; Nested only)
Dev: -0.024 R per trade [-0.060, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 119
Holdout: not run (did not pass dev)
Note: Identical to break-even after TP1 (vs live trial -0.000 R/trade). A swing exists at only 26 of 427 TP1 fills (median 5.5 candles after entry) and 62 of 171 TP2 fills; by then 35% is left and the 5-candle trail takes over.

## 2026-12-03 stop-struct-swing-htf (5e80be129058) - S2
Hypothesis: as S1 on the chart 4x up
Dev: -0.024 R per trade [-0.060, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 118
Holdout: not run (did not pass dev)
Note: Even rarer than S1 (1 of 427 TP1 fills, 15 of 172 TP2 fills): no effect vs the live trial (+0.000).

## 2026-12-03 stop-struct-step-lock (f1b81ea48562) - S3
Hypothesis: break-even after TP1, stop to TP1 after TP2 and to TP2 after TP3
Dev: -0.028 R per trade [-0.065, +0.008], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 147
Holdout: not run (did not pass dev)
Note: The only structure rule that acts on almost every TP2 (171/172), and it hurts: vs live trial -0.006 R/trade Nested, 29 winners cut (-15.6R), no loser saved. Lowest give-back on winners (1.14R vs 1.32R) but less kept in total.

## 2026-12-03 stop-struct-range (34e5b9febc16) - S4
Hypothesis: break-even after TP1, stop beyond the last 6+ candle range under 1.5 ATR, else S1
Dev: -0.023 R per trade [-0.058, +0.012], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 118
Holdout: not run (did not pass dev)
Note: vs live trial +0.002 R/trade Nested [+0.001, +0.003]: a real but negligible gain (+1.5R over 749 trades).

## 2026-12-03 stop-struct-no-be-swing-from-tp2 (fc7429c4bd1e) - S5, control for the break-even trial
Hypothesis: no break-even after TP1, S1 swing stop from TP2 on
Dev: +0.001 R per trade [-0.004, +0.005], periods better 1/2, passed no; trades 1128->1128, losers fixed 0, winners broken 7
Holdout: not run (did not pass dev)
Note: Same as the harness baseline (the structure part does almost nothing). Vs the live trial (break-even after TP1): +0.038 R per Nested trade [-0.015, +0.090], better in both periods, +28.3R; the break-even trial is the lever, not structure. Unproven (interval spans zero), consistent with stop-be-after-tp1.

(Holdout trials so far: 0. Dev trials: 11 distinct candidates.)
