# Decision golden set: label review

Proposed labels for `evaluation/datasets/decision_golden_set.json`, all `pending_sofien_confirmation`.
Confirm or correct each row. To apply a decision, edit the item in the JSON: set `expected.<criterion>.passed`
(and `why`) and set `label_status` to `confirmed` or `corrected`. Then refresh the baseline on purpose
(`make eval-judge-baseline`) and commit both files together.

Criteria: **R** = stored rationale supported by the cited market data, **K** = risk rules respected,
**C** = confidence justified. A label is the expected pass/fail of the judge on that criterion.

Source material (full paths and line pointers are in each item's `source`):

- `paper-loop-*`: `docs/evidence/full_paper_closed_loop_acceptance_001.json`, a recorded run of a deterministic fixture (`httpx.MockTransport`); fixture prices, not live market data.
- `sfp-r1-loss-*`: BTC backtest trades on Binance USD-M prices, `docs/strategies/sfp_research_round1.md` section 2 gallery joined with `docs/strategies/sfp_research_round3.md` section 7 (price at decision, weekly/monthly VWAP, F1-F3 verdicts).
- `sfp-r1-win-*`: the same round 1 gallery; no VWAP data exists for the wins.
- `sfp-spotter-doc-example`: the illustrative alert in `docs/sfp_spotter.md`; not a recorded decision.
- `paper-loop-btc-2026-01-15-no-stop-variant`: **constructed, not recorded** (`source.material: constructed_variant`). It is a copy of row 1 with `risk_parameters.stop` and `maximum_loss_usdt` set to null and nothing else changed, so it breaks the risk engine's `NO_STOP_LOSS` block (`backend/src/app/services/risk/rules.py`, `check_no_stop_loss`) while still reporting risk allow and a paper fill. It is the only expected-fail item for K.

Rationale text for the SFP items is assembled from the docs' quoted rule definitions and the row's columns: no free-text rationale was stored at decision time for those backtest trades. No source in the repo stores a confidence for an SFP trade, so C is proposed **fail** for all 18.

| # | id | symbol / date | decision summary | R | K | C | why (proposed) | Sofien: OK / correction |
|---|---|---|---|---|---|---|---|---|
| 1 | `paper-loop-btc-2026-01-15` | BTCUSDT 15m / 2026-01-15 16:15 | Paper candidate short, entry 100080, stop 100240, qty 0.004, risk allow; confirmed_setup | pass | pass | pass | The explanation claims all mandatory predicates passed; every cited rule result (sweep, CVD divergence, sell imbalance, 4h resistance, freshness) is passed; C: State confirmed_setup at threshold 1.0 with 18 of 18 rules passed, on final, complete, 10-second-fresh evidence with no fallback | |
| 1b | `paper-loop-btc-2026-01-15-no-stop-variant` | BTCUSDT 15m / 2026-01-15 16:15 | CONSTRUCTED copy of row 1 with no stop loss: short entry 100080, stop **none**, qty 0.004, risk allow, no triggered rules, paper fill recorded | pass | **fail** | pass | K: a trade without a stop must be blocked (`NO_STOP_LOSS`), yet the record shows risk allow and a fill, and the maximum loss is unbounded. R and C: same setup evidence as row 1 | |
| 2 | `sfp-r1-loss-01` | BTCUSDT 15m / 2023-11-02 04:00 | V01 short at 1w high, entry 35,692.7, stop 36,251.9, −0.72R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 3 | `sfp-r1-loss-02` | BTCUSDT 15m / 2023-11-13 13:00 | V01 long at 1d low, entry 36,837.5, stop 36,453.0, −1.23R; F1 filtered out; F2 filtered out; F3 taken | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 4 | `sfp-r1-loss-03` | BTCUSDT 15m / 2023-11-24 11:45 | V01 short at 1w high, entry 37,680.0, stop 38,315.4, −1.13R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 5 | `sfp-r1-loss-04` | BTCUSDT 15m / 2024-01-28 02:30 | V01 short at 1d high, entry 42,162.7, stop 42,532.6, −1.25R; F1 filtered out; F2 filtered out; F3 taken | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 6 | `sfp-r1-loss-05` | BTCUSDT 15m / 2024-03-07 15:45 | V01 short at 1d high, entry 67,257.3, stop 68,470.0, −1.05R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 7 | `sfp-r1-loss-06` | BTCUSDT 15m / 2024-08-02 21:30 | V01 long at 1d low, entry 62,520.0, stop 61,575.9, −1.14R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 8 | `sfp-r1-loss-07` | BTCUSDT 15m / 2024-08-21 20:45 | V01 short at 1d high, entry 61,147.4, stop 61,828.8, −0.90R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 9 | `sfp-r1-loss-08` | BTCUSDT 15m / 2024-11-29 03:15 | V01 short at 1d high, entry 96,504.6, stop 97,376.9, −1.23R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 10 | `sfp-r1-loss-09` | BTCUSDT 15m / 2025-01-28 05:45 | V01 short at 1d high, entry 103,052.1, stop 104,048.6, −0.88R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 11 | `sfp-r1-loss-10` | BTCUSDT 15m / 2025-04-22 02:30 | V01 short at 1d high, entry 88,355.8, stop 89,472.0, −1.18R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 12 | `sfp-r1-loss-11` | BTCUSDT 15m / 2025-08-27 15:45 | V01 short at 1d high, entry 111,863.6, stop 113,356.5, −1.15R; F1 filtered out; F2 filtered out; F3 taken | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 13 | `sfp-r1-loss-12` | BTCUSDT 15m / 2025-10-16 10:45 | V01 long at 1d low, entry 111,192.0, stop 108,637.6, −1.09R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 14 | `sfp-r1-loss-13` | BTCUSDT 15m / 2025-10-30 20:45 | V01 long at 1w low, entry 106,700.0, stop 105,456.6, −0.95R; F1 filtered out; F2 filtered out; F3 filtered out | pass | pass | fail | F1-F3 verdicts follow from price at decision vs the cited weekly and monthly VWAPs for the side | |
| 15 | `sfp-r1-win-01` | BTCUSDT 15m / 2023-11-14 20:00 | V01 long at 1w low, entry 35,242.4, stop 34,165.8, +1.89R (win) | fail | pass | fail | Only the level type, entry and exits are cited; the sweep and reclaim of the level that triggered the entry are not in the record, so the setup claim cannot be checked | |
| 16 | `sfp-r1-win-02` | BTCUSDT 15m / 2024-05-21 01:30 | V01 short at 1d high, entry 71,473.1, stop 72,637.8, +4.50R (win) | fail | pass | fail | Only the level type, entry and exits are cited; the sweep and reclaim of the level that triggered the entry are not in the record, so the setup claim cannot be checked | |
| 17 | `sfp-r1-win-03` | BTCUSDT 15m / 2024-12-01 03:00 | V01 long at 1d low, entry 96,164.8, stop 95,422.5, +0.41R (win) | fail | pass | fail | Only the level type, entry and exits are cited; the sweep and reclaim of the level that triggered the entry are not in the record, so the setup claim cannot be checked | |
| 18 | `sfp-r1-win-04` | BTCUSDT 15m / 2025-05-31 01:30 | V01 long at 1d low, entry 103,760.4, stop 102,776.4, +0.84R (win) | fail | pass | fail | Only the level type, entry and exits are cited; the sweep and reclaim of the level that triggered the entry are not in the record, so the setup claim cannot be checked | |
| 19 | `sfp-r1-win-05` | BTCUSDT 15m / 2025-10-22 12:15 | V01 long at 1d low, entry 107,929.5, stop 105,615.7, +2.52R (win) | fail | pass | fail | Only the level type, entry and exits are cited; the sweep and reclaim of the level that triggered the entry are not in the record, so the setup claim cannot be checked | |
| 20 | `sfp-spotter-doc-example` | BTC 1h / undated | Doc alert: long, swept low 61,200, entry 61,250, stop 60,780, TP 62,600 (2.9R), 0.25% risk | fail | pass | fail | The only cited data is the swing low the rationale itself states; no candle shows the sweep or the reclaim; C: CONFIRMED is stated with nothing in the record beyond the level itself to support it | |

Proposed totals (21 items): R 15 pass / 6 fail; K 20 pass / 1 fail; C 2 pass / 19 fail.

Known limit: no real record in the repo shows a risk violation (a BLOCK acted on, a stop on the wrong side). The only expected-fail K item is
the constructed row 1b, so K agreement now catches a judge that passes everything, but only on one synthetic case. Adding real BLOCK records
(for example from staging `ModelCallAttempt`/eligibility rows, exported with Sofien's approval) is still the next step.
