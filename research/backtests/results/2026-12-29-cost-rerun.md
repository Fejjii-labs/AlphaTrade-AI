# Backtest re-run with slippage and funding (29 Dec 2026)

Research only. No live code, database, setting or order was touched. Every figure below comes from this run unless it is marked as coming from an earlier report.

## Summary

- **No strategy passes the blind gate** on the out-of-sample period.
- **Nested 1h N2+** is the only main set that is positive overall (+0.045R/trade), but all of that comes from the last period (+0.194R) after a negative in-sample period (-0.070R). It clears the gate's expectancy bar out of sample and fails only on coin concentration.
- **D-line under the docB rules loses money** (-0.091R/trade) in both periods and on all five coins.
- **SFP V05** is negative overall (-0.032R/trade) and on 2020–2023 (-0.045R/trade).
- **Recommendation 1:** set the blind-gate max-drawdown limit at **20R** (20% of equity at 1% risk per trade).
- **Recommendation 2:** run D-line at **half size** on demo. It is not a candidate for real money at any size.

## Data and method

- **Data:** Binance USD-M perpetual candles and funding history from the free public archive `data.binance.vision`. Entries from 2023-11-01 to 2026-11-30 (UTC). Coins: BTC, ETH, ZEC (full range), TAO (from 2024-04-11) and HYPE (from 2025-05-30). No missing 1-minute bars. The window stops at the end of November because December's funding archive is not published yet.
- **SFP extra period:** 2020-01-01 to 2023-10-31 on BTC, ETH and ZEC, the period SFP round 3 used.
- **Split:** in-sample before 2025-11-01, out-of-sample from then on (the split of the 26 Nov three-year report). Halves divide the calendar at 2025-05-17.
- **Costs** (`execution_costs.py`): 0.06% taker fee per side (SFP's limit entry pays 0.02% maker, as in its own engine); 5 bps slippage per side on market entries, stop and trailing-stop exits and end-of-data exits (stop multiplier 1.0, the module default); limit entries and target exits fill at their price; funding at the actual Binance settlements. Costs are positive when paid, so net = gross − fees − slippage − funding.
- **Metrics:** a win is a trade with net R > 0. Drawdown and losing streak follow exit order. One position per coin within each strategy. ± is one standard error.

| Set | Definition |
|---|---|
| Nested 1h N2+ | Bot detector, stage N2 or later. Live ladder: TP1 0.75R (15%), TP2/TP3 at the first of the measured move and the 4x swing (swings built as live does, via `research/lab/build_trades.py`), no break-even, 15% runner trailing 5 candles. |
| D-line docB | `dline_1m_study.py` simulator in docB mode and the default view of `dline_docb.py`: 30m+1h, stop >=1%, live checks, 0.06% on every entry, break-even after TP1. Market entry at the breakout, which is the entry the demo bot supports. |
| SFP V05 | The frozen primary variant of SFP round 1 (1h, daily and weekly levels, confluence >=2, limit entry, wide stop), unchanged. |

## Results, full period

| Set | Trades | Win | Gross R | Fees R | Slippage R | Funding R | Net R | Net R/trade (±1 SE) | Max DD R | Losing streak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Nested 1h N2+ | 334 | 42.5% | +43.6 | 17.0 | 11.6 | -0.13 | +15.1 | +0.045 ±0.071 | 25.4 | 11 |
| D-line docB (30m+1h, stop >=1%, breakout) | 1077 | 39.4% | +36.5 | 78.0 | 58.5 | -1.91 | -98.1 | -0.091 ±0.048 | 110.2 | 12 |
| SFP V05 | 717 | 25.0% | +32.5 | 39.0 | 18.3 | -1.95 | -22.9 | -0.032 ±0.067 | 91.9 | 18 |

## In-sample vs out-of-sample and halves

| Set | Trades | Win | Gross R | Fees R | Slippage R | Funding R | Net R | Net R/trade (±1 SE) | Max DD R | Losing streak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Nested 1h N2+: In-sample | 188 | 37.2% | +3.7 | 9.9 | 6.9 | 0.16 | -13.2 | -0.070 ±0.094 | 25.4 | 11 |
| Nested 1h N2+: Out-of-sample | 146 | 49.3% | +39.9 | 7.1 | 4.7 | -0.29 | +28.4 | +0.194 ±0.107 | 12.4 | 8 |
| Nested 1h N2+: First half | 136 | 38.2% | +7.6 | 7.2 | 5.0 | 0.09 | -4.7 | -0.034 ±0.113 | 19.5 | 8 |
| Nested 1h N2+: Second half | 198 | 45.5% | +35.9 | 9.8 | 6.6 | -0.22 | +19.8 | +0.100 ±0.091 | 19.1 | 11 |
| D-line docB (30m+1h, stop >=1%, breakout): In-sample | 620 | 37.7% | +4.7 | 45.4 | 34.2 | -1.84 | -73.0 | -0.118 ±0.065 | 88.7 | 12 |
| D-line docB (30m+1h, stop >=1%, breakout): Out-of-sample | 457 | 41.6% | +31.8 | 32.6 | 24.3 | -0.07 | -25.1 | -0.055 ±0.073 | 42.0 | 9 |
| D-line docB (30m+1h, stop >=1%, breakout): First half | 453 | 38.0% | +35.4 | 33.2 | 24.8 | -1.76 | -20.9 | -0.046 ±0.080 | 34.6 | 12 |
| D-line docB (30m+1h, stop >=1%, breakout): Second half | 624 | 40.4% | +1.1 | 44.8 | 33.6 | -0.15 | -77.2 | -0.124 ±0.060 | 84.5 | 11 |
| SFP V05: In-sample | 469 | 23.2% | -4.4 | 25.3 | 11.9 | -1.55 | -40.1 | -0.085 ±0.081 | 91.9 | 18 |
| SFP V05: Out-of-sample | 248 | 28.2% | +36.9 | 13.7 | 6.4 | -0.40 | +17.2 | +0.069 ±0.118 | 25.2 | 11 |
| SFP V05: First half | 327 | 23.9% | -11.8 | 17.6 | 8.2 | -1.01 | -36.5 | -0.112 ±0.094 | 73.0 | 17 |
| SFP V05: Second half | 390 | 25.9% | +44.3 | 21.5 | 10.1 | -0.94 | +13.6 | +0.035 ±0.095 | 30.0 | 18 |
| SFP V05: 2020–2023 (BTC, ETH, ZEC) | 536 | 25.9% | +11.9 | 27.0 | 12.6 | -3.59 | -24.1 | -0.045 ±0.073 | 85.6 | 18 |

Net R/trade by year (trades):

| Set | Nov 2023–Oct 2024 | Nov 2024–Oct 2025 | Nov 2025–Nov 2026 |
|---|---:|---:|---:|
| Nested 1h N2+ | -0.023 (84) | -0.108 (104) | +0.194 (146) |
| D-line docB (30m+1h, stop >=1%, breakout) | -0.045 (253) | -0.168 (367) | -0.055 (457) |
| SFP V05 | +0.030 (208) | -0.177 (261) | +0.069 (248) |
| D-line docB, retest only | -0.098 (167) | -0.141 (250) | +0.090 (304) |
| D-line docB, half/half | -0.040 (249) | -0.155 (366) | -0.016 (454) |
| D-line playbook (15m+30m+1h, half/half, fee rule only) | -0.109 (570) | -0.166 (789) | -0.082 (969) |
| D-line 1h, stop >=1.5%, break-even on | +0.230 (77) | -0.028 (122) | -0.149 (145) |
| D-line live config (1h, stop >=1.5%, break-even off) | +0.246 (73) | +0.160 (116) | -0.081 (141) |
| Nested 1h N2+, older swing rule | +0.132 (66) | -0.015 (82) | +0.218 (127) |

## Per coin

Net R (trades, share of total net R). The share is omitted when total net R is not positive.

| Set | Period | BTC | ETH | ZEC | TAO | HYPE |
|---|---|---:|---:|---:|---:|---:|
| Nested 1h N2+ | Full | +2.2 (55, 15%) | -18.8 (68, -124%) | +9.4 (78, 62%) | +19.0 (85, 125%) | +3.4 (48, 22%) |
| Nested 1h N2+ | In-sample | -0.3 (38) | -15.9 (50) | -7.9 (41) | +10.4 (49) | +0.5 (10) |
| Nested 1h N2+ | Out-of-sample | +2.5 (17, 9%) | -2.9 (18, -10%) | +17.3 (37, 61%) | +8.6 (36, 30%) | +2.9 (38, 10%) |
| D-line docB (30m+1h, stop >=1%, breakout) | Full | -14.2 (110) | -6.3 (198) | -31.2 (324) | -12.3 (286) | -34.2 (159) |
| D-line docB (30m+1h, stop >=1%, breakout) | In-sample | -11.5 (73) | -12.8 (135) | -21.2 (197) | -9.0 (175) | -18.6 (40) |
| D-line docB (30m+1h, stop >=1%, breakout) | Out-of-sample | -2.7 (37) | +6.6 (63) | -10.0 (127) | -3.3 (111) | -15.6 (119) |
| SFP V05 | Full | +21.4 (175) | -15.1 (151) | -7.7 (170) | -15.8 (132) | -5.7 (89) |
| SFP V05 | In-sample | +30.3 (121) | -16.0 (100) | -14.3 (129) | -34.1 (88) | -6.0 (31) |
| SFP V05 | Out-of-sample | -9.0 (54, -52%) | +0.9 (51, 5%) | +6.6 (41, 39%) | +18.3 (44, 107%) | +0.3 (58, 2%) |
| D-line live config (1h, stop >=1.5%, break-even off) | Full | +0.3 (25, 1%) | +25.1 (53, 100%) | +10.1 (107, 40%) | +10.1 (93, 40%) | -20.5 (52, -81%) |
| D-line live config (1h, stop >=1.5%, break-even off) | In-sample | -1.2 (20, -3%) | +16.8 (35, 46%) | +12.1 (61, 33%) | +14.6 (62, 40%) | -5.7 (11, -16%) |
| D-line live config (1h, stop >=1.5%, break-even off) | Out-of-sample | +1.6 (5) | +8.3 (18) | -1.9 (46) | -4.5 (31) | -14.8 (41) |
| D-line docB, retest only | Full | -11.3 (72) | +28.7 (127) | -18.7 (220) | -5.9 (195) | -17.1 (107) |
| D-line docB, retest only | In-sample | -11.4 (47) | +0.3 (84) | -21.1 (129) | -7.4 (129) | -12.1 (28) |
| D-line docB, retest only | Out-of-sample | +0.0 (25, 0%) | +28.4 (43, 104%) | +2.4 (91, 9%) | +1.5 (66, 5%) | -5.0 (79, -18%) |
| SFP V05 | 2020–2023 | -23.6 (169) | -19.9 (177) | +19.5 (190) | – | – |

## Blind gate

`blind_test_gate.py` defaults: >=50 trades, >=+0.15R net per trade, max drawdown <=20R, no coin above 50% of net profit. Applied to the out-of-sample period.

| Set | Verdict | Failed checks |
|---|---|---|
| Nested 1h N2+ | FAIL | concentration: ZECUSDT is 60.9% of total net profit > 50% |
| D-line docB (30m+1h, stop >=1%, breakout) | FAIL | expectancy: -0.055R/trade < +0.15R; drawdown: 41.95R > 20.00R; concentration: total net profit is not positive |
| SFP V05 | FAIL | expectancy: +0.069R/trade < +0.15R; drawdown: 25.22R > 20.00R; concentration: TAOUSDT is 106.6% of total net profit > 50% |
| D-line docB, retest only | FAIL | expectancy: +0.090R/trade < +0.15R; concentration: ETHUSDT is 104.2% of total net profit > 50% |
| D-line docB, half/half | FAIL | expectancy: -0.016R/trade < +0.15R; drawdown: 26.24R > 20.00R; concentration: total net profit is not positive |
| D-line playbook (15m+30m+1h, half/half, fee rule only) | FAIL | expectancy: -0.082R/trade < +0.15R; drawdown: 94.57R > 20.00R; concentration: total net profit is not positive |
| D-line 1h, stop >=1.5%, break-even on | FAIL | expectancy: -0.149R/trade < +0.15R; drawdown: 23.95R > 20.00R; concentration: total net profit is not positive |
| D-line live config (1h, stop >=1.5%, break-even off) | FAIL | expectancy: -0.081R/trade < +0.15R; concentration: total net profit is not positive |
| Nested 1h N2+, older swing rule | FAIL | concentration: ZECUSDT is 55.4% of total net profit > 50% |
| SFP V05, 2020–2023 | FAIL | expectancy: -0.045R/trade < +0.15R; drawdown: 85.58R > 20.00R; concentration: total net profit is not positive |

This is a scoring exercise, not proof of blindness: the period from Nov 2025 has been inspected in several earlier studies.

## Other variants

All variants that were run are listed. The older Nested swing rule was added after the first result, to reconcile it with the 26 Nov report.

| Set | Trades | Win | Gross R | Fees R | Slippage R | Funding R | Net R | Net R/trade (±1 SE) | Max DD R | Losing streak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| D-line docB, retest only: full | 721 | 39.0% | +47.1 | 54.5 | 18.4 | -1.35 | -24.3 | -0.034 ±0.064 | 61.0 | 12 |
| D-line docB, retest only: in-sample | 417 | 35.5% | -9.9 | 32.0 | 11.1 | -1.35 | -51.6 | -0.124 ±0.082 | 56.0 | 12 |
| D-line docB, retest only: out-of-sample | 304 | 43.8% | +57.0 | 22.4 | 7.3 | 0.01 | +27.3 | +0.090 ±0.102 | 16.9 | 7 |
| D-line docB, half/half: full | 1069 | 40.3% | +40.9 | 75.2 | 41.5 | -1.88 | -74.0 | -0.069 ±0.046 | 90.2 | 12 |
| D-line docB, half/half: in-sample | 615 | 38.4% | -0.0 | 44.0 | 24.4 | -1.81 | -66.7 | -0.108 ±0.061 | 79.4 | 12 |
| D-line docB, half/half: out-of-sample | 454 | 43.0% | +40.9 | 31.2 | 17.1 | -0.07 | -7.3 | -0.016 ±0.071 | 26.2 | 9 |
| D-line playbook (15m+30m+1h, half/half, fee rule only): full | 2328 | 35.8% | +30.0 | 192.7 | 112.8 | -2.26 | -273.3 | -0.117 ±0.030 | 274.5 | 16 |
| D-line playbook (15m+30m+1h, half/half, fee rule only): in-sample | 1359 | 34.2% | -16.3 | 113.0 | 66.1 | -2.02 | -193.4 | -0.142 ±0.039 | 194.1 | 16 |
| D-line playbook (15m+30m+1h, half/half, fee rule only): out-of-sample | 969 | 38.1% | +46.4 | 79.7 | 46.7 | -0.25 | -79.8 | -0.082 ±0.045 | 94.6 | 13 |
| D-line 1h, stop >=1.5%, break-even on: full | 344 | 42.4% | +22.9 | 17.6 | 13.2 | -0.65 | -7.3 | -0.021 ±0.086 | 38.6 | 9 |
| D-line 1h, stop >=1.5%, break-even on: in-sample | 199 | 45.7% | +31.0 | 9.9 | 7.4 | -0.63 | +14.3 | +0.072 ±0.116 | 21.4 | 8 |
| D-line 1h, stop >=1.5%, break-even on: out-of-sample | 145 | 37.9% | -8.1 | 7.7 | 5.8 | -0.01 | -21.6 | -0.149 ±0.128 | 24.0 | 9 |
| D-line live config (1h, stop >=1.5%, break-even off): full | 330 | 28.8% | +53.6 | 16.9 | 12.2 | -0.69 | +25.2 | +0.076 ±0.102 | 22.9 | 12 |
| D-line live config (1h, stop >=1.5%, break-even off): in-sample | 189 | 32.8% | +51.8 | 9.3 | 6.7 | -0.71 | +36.6 | +0.193 ±0.135 | 12.0 | 12 |
| D-line live config (1h, stop >=1.5%, break-even off): out-of-sample | 141 | 23.4% | +1.7 | 7.5 | 5.6 | 0.02 | -11.4 | -0.081 ±0.153 | 17.9 | 10 |
| Nested 1h N2+, older swing rule: full | 275 | 45.8% | +58.2 | 13.9 | 9.4 | -0.16 | +35.1 | +0.128 ±0.079 | 15.7 | 9 |
| Nested 1h N2+, older swing rule: in-sample | 148 | 41.2% | +21.0 | 7.9 | 5.4 | 0.16 | +7.4 | +0.050 ±0.112 | 15.7 | 9 |
| Nested 1h N2+, older swing rule: out-of-sample | 127 | 51.2% | +37.3 | 6.0 | 3.9 | -0.32 | +27.7 | +0.218 ±0.112 | 8.4 | 7 |

Halves, net R/trade (first / second): D-line docB, retest only -0.090 / +0.008; D-line docB, half/half -0.051 / -0.083; D-line playbook (15m+30m+1h, half/half, fee rule only) -0.112 / -0.121; D-line 1h, stop >=1.5%, break-even on +0.170 / -0.162; D-line live config (1h, stop >=1.5%, break-even off) +0.285 / -0.074; Nested 1h N2+, older swing rule +0.107 / +0.141.

In the half/half variants each leg risks 0.5R, and an unfilled or refused retest leg counts as 0. The playbook variant adds 15m and drops the 1% stop floor, keeping the live fee rule (about 0.7%).

## Slippage sensitivity

Net R/trade, full period / out-of-sample, same trades. Funding stays on in every column.

| Set | 0 bps | 2 bps | 3 bps | 5 bps | 10 bps |
|---|---:|---:|---:|---:|---:|
| Nested 1h N2+ | +0.080 / +0.227 | +0.066 / +0.214 | +0.059 / +0.207 | +0.045 / +0.194 | +0.011 / +0.162 |
| D-line docB (30m+1h, stop >=1%, breakout) | -0.037 / -0.002 | -0.059 / -0.023 | -0.069 / -0.034 | -0.091 / -0.055 | -0.145 / -0.108 |
| SFP V05 | -0.006 / +0.095 | -0.017 / +0.085 | -0.022 / +0.080 | -0.032 / +0.069 | -0.057 / +0.043 |
| D-line docB, retest only | -0.008 / +0.114 | -0.018 / +0.104 | -0.024 / +0.099 | -0.034 / +0.090 | -0.059 / +0.066 |
| D-line docB, half/half | -0.030 / +0.021 | -0.046 / +0.006 | -0.054 / -0.001 | -0.069 / -0.016 | -0.108 / -0.054 |
| D-line playbook (15m+30m+1h, half/half, fee rule only) | -0.069 / -0.034 | -0.088 / -0.053 | -0.098 / -0.063 | -0.117 / -0.082 | -0.166 / -0.131 |
| D-line 1h, stop >=1.5%, break-even on | +0.017 / -0.109 | +0.002 / -0.125 | -0.006 / -0.133 | -0.021 / -0.149 | -0.060 / -0.189 |
| D-line live config (1h, stop >=1.5%, break-even off) | +0.113 / -0.041 | +0.099 / -0.057 | +0.091 / -0.065 | +0.076 / -0.081 | +0.039 / -0.120 |
| Nested 1h N2+, older swing rule | +0.162 / +0.249 | +0.148 / +0.237 | +0.141 / +0.230 | +0.128 / +0.218 | +0.094 / +0.187 |

## Check against earlier reports

- SFP 2020–2023 reproduces round 3: 169 BTC trades, -23.6R (-0.140R/trade), and 536 trades over three coins.
- The older Nested swing rule gives 148 in-sample trades, the same count as the 26 Nov report, and +0.249R/trade out of sample without slippage (that report: +0.260R on 125 trades, to 25 Nov 2026).
- The D-line live config gives 189 / 141 trades (26 Nov report: 190 / 141).

## Recommendation 1: max-drawdown limit of 20R

**Method.** 10,000 bootstrap paths per cell, resampling blocks of 5 consecutive trades so that clustered losses survive. Each strategy's trades are shifted to a true mean of +0.15R, the weakest edge the gate accepts. The drawdown check can only change the verdict on paths that also clear the +0.15R expectancy check, so the limit is read from those paths. The target length is **150 trades**, close to the 13-month out-of-sample counts of Nested (146) and live-config D-line (141). The horizon and the use of qualifying paths were chosen after seeing the bootstrap table.

95th-percentile max drawdown in R, paths that clear +0.15R:

| Trades | Nested | D-line docB | D-line live | SFP |
|---:|---:|---:|---:|---:|
| 50 | 10.4 | 11.5 | 12.9 | 12.5 |
| 100 | 14.5 | 15.6 | 18.1 | 17.2 |
| 150 | 16.9 | 19.2 | 21.5 | 20.6 |
| 200 | 19.0 | 21.6 | 24.4 | 23.1 |

At 150 trades:

| Payoff shape | Median | p95 | p99 | Good paths rejected at 15R | at 20R | at 25R | p95, all paths incl. failures |
|---|---:|---:|---:|---:|---:|---:|---:|
| Nested | 10.2 | 16.9 | 21.0 | 10.9% | 1.5% | 0.2% | 24.6 |
| D-line docB | 11.4 | 19.2 | 23.4 | 18.9% | 3.8% | 0.6% | 26.8 |
| D-line live | 13.1 | 21.5 | 25.9 | 33.0% | 8.1% | 1.4% | 31.0 |
| SFP | 12.4 | 20.6 | 25.5 | 25.8% | 6.0% | 1.2% | 29.2 |

**Why 20R.**
- The p95 values at 150 trades run from 16.9R to 21.5R and average 19.5R. 20R is the round number in that range.
- 15R would reject 10.9% / 18.9% / 33.0% / 25.8% of qualifying paths (Nested / D-line docB / D-line live / SFP). 25R would almost never bind.
- In equity terms 20R is **20% at 1% risk per trade**, 10% at 0.5% and 5% at 0.25% (fixed risk, no compounding). 20% is a lot for real money, so the limit fits best with risk of 0.5% or less per trade.
- This confirms the placeholder, so `blind_test_gate.py` needs no change.

**Caveats.** A fixed cap depends on sample length: at 50 trades 20R almost never binds, and from about 200 trades it rejects more good strategies. The cap also adds little protection against luck: 23.6% / 24.9% / 27.3% / 26.7% of zero-edge paths clear +0.15R over 50 trades, and nearly all of those stay inside 20R. Requiring more than 50 trades would help more than tightening the cap.

## Recommendation 2: D-line at half size on demo

Between full and half, choose **half**. For reference, `docs/current_status.md` recorded 1% risk for D-line on 30 Nov, which would make half size 0.5%. Current settings were not read.

- **No demonstrated edge.** The docB set makes -0.091R ±0.048 per trade over 1077 trades and is still -0.037R with no slippage. The live config, the best D-line variant here, makes +0.076R ±0.102 (t = 0.75).
- **Unstable over time.** docB: -0.118R in-sample, -0.055R out-of-sample, -0.046R and -0.124R by half. Live config: +0.193R in-sample, where its filters were chosen, then -0.081R out-of-sample; halves +0.285R and -0.074R.
- **Weak across coins.** docB loses on all five coins. In the live config ETH supplies +25.1R of +25.2R (99.7%). The retest variant's out-of-sample gain is also ETH (104.2% of profit), and demo does not support retest entries.
- **Drawdown.** Observed: 110.2R (docB) and 22.9R (live config). Over 100 trades, resampling the live config as observed gives a median drawdown of 15.9R and a p95 of 31.2R. That p95 is 31.2% of equity at 1% risk and 15.6% at 0.5%.
- The closest variant to the playbook (15m included, half/half entry, no 1% floor) do worst: -0.117R/trade.

Half size is the better of the two options offered. On this evidence D-line should stay on demo only, and pausing it would also be defensible. Revisit full size only after it passes the gate on data that was not used to choose it.

## Limitations

- Binance prices and funding stand in for BloFin. Slippage is an assumption, not measured from fills.
- The out-of-sample period has been seen before. The 2020–2023 holdout of the trade lab was left closed for Nested and D-line.
- Strategies were run separately. Live trading shares one position per coin across strategies and timeframes.
- Drawdown uses closed trades only, so open losses and simultaneous stop-outs are understated.
- The D-line detector ran in chunks of 1,500 candles with 1,000 candles of warm-up. On HYPE 1h this gave the same 96 signals as one continuous scan. The live bot scans 256 candles.
- The docB simulator moves the stop to the exact entry from the next candle and only uses 1-minute bars on ambiguous candles. The live-config and Nested sets use the minute-by-minute simulator.
- Nested's result depends on how higher-timeframe swings are built (+0.045R vs +0.128R). Liquidation buffers, minimum order sizes and daily loss limits are not modelled.
- TAO and HYPE have shorter histories, so the second half holds more trades.
- Shifting a losing strategy's trades up to +0.15R is an approximation of what a passing strategy would look like.

## Reproduce

```bash
D=/path/outside/repo; S=BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT
python3 research/backtests/download_klines.py $D/klines $S 15m,30m,1h,2h,4h,1d 2023-11 2026-12-01
python3 research/backtests/download_klines.py $D/klines1m $S 1m 2023-11 2026-12-01
python3 research/backtests/download_klines.py $D/funding $S funding 2023-11 2026-12-01
# remove any 2026-12-01 daily files; for the SFP extra period download 2020-01..2023-11 into $OLD
cd backend
for c in BTCUSDT ETHUSDT ZECUSDT TAOUSDT HYPEUSDT; do
  PYTHONPATH=src .venv/bin/python ../research/lab/signals.py $D $c nested 1h 2023-11-01 2026-12-01
  for tf in 15m 30m 1h; do PYTHONPATH=src .venv/bin/python ../research/backtests/cost_rerun_dline.py $D $c $tf; done
done
.venv/bin/python -I ../research/backtests/cost_rerun.py $D result.json $OLD
```

Full output: `2026-12-29-cost-rerun.json`.
