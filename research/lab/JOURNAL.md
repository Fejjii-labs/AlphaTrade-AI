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
