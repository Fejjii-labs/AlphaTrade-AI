# Strategy backtests (research, not production code)

One-off replays of the bot's own strategy detectors on Binance USD-M history, with the
live BloFin demo execution checks and BloFin fees. The results of the first runs are in
`docs/strategies/backtest_report_2026-11.md`; the agreed strategy design is in
`docs/strategies/strategy_spec_v1.md`.

These scripts import the backend (`app.*`), so run them with the backend virtualenv and
`backend/src` on the path. They read CSV klines from a data folder and write JSON results.

```bash
cd backend
# 1. data (untrusted: keep it outside the code folders)
.venv/bin/python ../research/backtests/download_klines.py /tmp/bt-data \
  BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT 15m,30m,1h,2h,4h 2025-11 2026-11-24
.venv/bin/python ../research/backtests/download_klines.py /tmp/bt-data1m \
  BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT 1m 2025-11 2026-11-24
# 2. a study, one coin per process (they are CPU bound; run 4 in parallel on 4 cores)
PYTHONPATH=src .venv/bin/python ../research/backtests/dline_1m_study.py /tmp/bt-data /tmp/bt-data1m out1m_BTCUSDT.json BTCUSDT
PYTHONPATH=src .venv/bin/python ../research/backtests/sfp_nested_study.py /tmp/bt-data /tmp/bt-data1m sn_nested_BTCUSDT.json BTCUSDT nested 15m,30m,1h
PYTHONPATH=src .venv/bin/python ../research/backtests/sfp_levels_study.py /tmp/bt-data /tmp/bt-data1m lvl_BTCUSDT.json BTCUSDT
# 3. summaries (read every out*/sn_*/lvl_* JSON in the folder)
python3 ../research/backtests/analyze1m.py <folder>     # D-line
python3 ../research/backtests/analyze_sn.py <folder>    # Nested / SFP (bot detector)
python3 ../research/backtests/analyze_lvl.py <folder>   # SFP at 4h/8h/daily levels
```

Keep the downloaded data folders outside `backend/` and `research/`; the scripts only read
CSV files from the folders you pass.

| Script | What it does |
|---|---|
| `dline_retest_study.py` | D-line breakout vs retest vs half-half; shared CSV loader (`load_bars`) and tick sizes |
| `dline_1m_study.py` | D-line ladder exits with ambiguous candles settled on 1-minute bars; generic ladder `simulate()` (TP steps, break-even after TP1, 5-candle runner trail) |
| `sfp_nested_study.py` | Nested (rolling 256-bar window, as live) and SFP (bot detector) with every live demo check; SFP fixed-R target variants |
| `sfp_levels_study.py` | SFP at the previous 4h/8h/daily high/low with stepped exits |
| `analyze*.py` | Summaries: net R, win rate, drawdown, per timeframe/stage/stop distance/coin/month |

Known limits of the one-year scripts above: Binance candles stand in for BloFin prices;
funding and slippage are not modelled; one position per coin is applied per strategy, not
across strategies.

## Three-year study with a blind test year (`bt3y_*.py`)

Results: `docs/strategies/backtest_report_2026-11-26.md`. Settings are chosen on entries
before 1 Nov 2025 only and then scored once on the year after it. The `bt3y_*` scripts do
not import the backend: they post-process the JSON written by the studies above (so the
signals still come from the bot's own detectors) and need only `numpy`.

```bash
D=/path/outside/the/repo/bt-data          # klines/ klines1m/ funding/ cache/ out/
cd backend
# 1. data: 3 years of candles, 1-minute candles and funding
.venv/bin/python ../research/backtests/download_klines.py $D/klines \
  BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT 15m,30m,1h,2h,4h,1d 2023-11 2026-11-25
.venv/bin/python ../research/backtests/download_klines.py $D/klines1m \
  BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT 1m 2023-11 2026-11-25
.venv/bin/python ../research/backtests/download_klines.py $D/funding \
  BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT funding 2023-11 2026-10-31
# 2. signals from the bot's detectors (existing studies). The D-line detector is slow on
#    long histories, so run it on yearly folders that overlap by one month and name the
#    outputs out/dline_<SYMBOL>_A|B|C.json (A = to Oct 2024, B = to Oct 2025, C = the rest).
PYTHONPATH=src .venv/bin/python ../research/backtests/dline_1m_study.py <klines_A> <klines1m_A> $D/out/dline_BTCUSDT_A.json BTCUSDT
PYTHONPATH=src .venv/bin/python ../research/backtests/sfp_nested_study.py $D/klines $D/klines1m $D/out/sn_nested_BTCUSDT_15m.json BTCUSDT nested 15m
SFP_MIN_SWEEP=0.003 PYTHONPATH=src .venv/bin/python ../research/backtests/sfp_nested_study.py $D/klines $D/klines1m $D/out/sn_sfp_BTCUSDT.json BTCUSDT sfp 15m,30m,1h,4h
# 3. replay every signal under every exit scenario (seconds per coin), and SFP at levels
python3 -I ../research/backtests/bt3y_simulate.py $D BTCUSDT
python3 -I ../research/backtests/bt3y_levels.py $D BTCUSDT
# 4. choose in-sample (never reads the blind year), then score both periods once
python3 -I ../research/backtests/bt3y_analyze.py $D select
python3 -I ../research/backtests/bt3y_analyze.py $D lvl-select
python3 -I ../research/backtests/bt3y_analyze.py $D final
python3 -I ../research/backtests/bt3y_analyze.py $D lvl-final
```

| Script | What it does |
|---|---|
| `bt3y_common.py` | Loaders (cached arrays, gap-free 1-minute grid, funding), the live pre-trade checks, market regime, and a minute-by-minute ladder simulator (stop first inside a minute, break-even after TP1, runner trail on closed candles, fees on every exit, funding estimate) |
| `bt3y_simulate.py` | Replays each D-line / Nested / SFP signal under every exit scenario (live exits; TP1 0.75/1/1.5R; break-even on/off; trail 3/5/8; target placement; D-line breakout vs retest) |
| `bt3y_levels.py` | SFP at the previous 4h / 8h / daily / weekly high and low: same- or next-candle reclaim, confirmation candle, tick or ATR stop, market or retest entry |
| `bt3y_analyze.py` | In-sample selection by a fixed rule (`select`, `lvl-select`), then in-sample vs blind tables, breakdowns and all strategies together with one position per coin (`final`, `lvl-final`) |

Limits: Binance candles stand in for BloFin prices; funding is an estimate from Binance
funding rates; slippage is not modelled; D-line on 4h is not covered (the detector accepts
15m, 30m and 1h only).

## SFP research round 1: higher-timeframe levels (`sfp_r1/`)

Results: `docs/strategies/sfp_research_round1.md`; brief:
`docs/strategies/briefs/sfp_research_round1.md`. Plain numpy + matplotlib, no backend import
(except the live-bot SFP replay, which reuses `sfp_nested_study.py`). Design years are entries
from 1 Nov 2023 to 31 Oct 2025; the blind year runs from 1 Nov 2025. The exact commands are
in section 6 of the report.

| Script | What it does |
|---|---|
| `data.py` | Candles (15m, 1h, 4h, 1d; weekly and monthly built from UTC days), 1-minute grid, funding, periods, Tunis time |
| `levels.py` | Previous 4h / daily / weekly / monthly highs and lows, equal highs/lows, level life, confluence |
| `signals.py` | First sweep of each level and the close back inside (same or next candle) |
| `entries.py`, `stops.py`, `exits.py` | Entry a/b/c, stop a/b/c, exit ladders (one small module each, to add variants) |
| `engine.py` | One variant on one coin: filters, live checks, one position per coin, 1-minute simulation with fees, slippage and funding |
| `classify.py`, `gallery.py` | Loss reasons and PNG trade charts |
| `step1.py` | Step 1: failure gallery and loss-reason tables (HTF default and the live bot's SFP) |
| `explore.py` | Step 2: 882 settings per coin on the design years only |
| `frozen_variants.json` | The 12 variants fixed before the blind run |
| `blind_run.py` | Step 3: runs the frozen list once on both periods (refuses if the list is not committed) |
| `stats.py`, `tables.py` | Summaries and the report's markdown tables |

## Break-even after TP1 check (`be_*.py`)

Plan and results: `docs/strategies/breakeven_check_2026-12-02.md`. Tests four stop rules after entry
(V0 stop stays, V1 break-even plus fees after TP1, V2 -0.5R after TP1, V3 break-even plus fees at +1R)
on the live ladders of Nested (1h, 30m, 15m with the 4h trend) and D-line 1h, on the same trades.

| Script | What it does |
|---|---|
| `be_signals.py` | Raw detector signals (Nested, D-line) for a symbol, timeframe and date range; no simulation |
| `be_variants.py` | Builds the live ladder and pre-trade checks per signal, fixes the trade set from V0 at 3 bps, replays V0..V3 at 0/3/5 bps; `--selftest` checks V0/V1 against `bt3y_common.simulate` |
| `be_analyze.py` | Paired differences with a bootstrap interval, max drawdown, yearly blocks, the pass rule and diagnostics, as markdown |

## Nested fresh check, 2020-2023 (`nfc_*.py`)

Results: `docs/strategies/nested_fresh_check_2026-12-02.md` (plan committed before the run).
Signals come from `sfp_nested_study.py` as above, on BTC, ETH and ZEC data from 2020-01 to 2023-11.

| Script | What it does |
|---|---|
| `nfc_simulate.py` | Replays Nested N2+ signals with the live ladder (`B|0.75|0|5|first`, plus a break-even sensitivity) at 0, 3 and 5 bps slippage; stores the 4h trend per signal |
| `nfc_analyze.py` | The pre-registered tables: per variant, per year, per coin, pass rule at 3 bps |

## SOL and XRP check (`solxrp_*.py`)

Results: `docs/strategies/sol_xrp_backtest_2026-12-07.md`. Wrappers around the scripts above (none of them edited): `solxrp_signals.py` adds the SOL/XRP tick sizes and runs the detectors (Nested, SFP, D-line 1h); `solxrp_simulate.py` runs `bt3y_simulate.py` with the live exits only; `solxrp_analyze.py` prints per-coin and per-year R tables with the live filters (D-line stop >= 1.5%, Nested N2+, Nested 15m with the 4h trend). Commands are in section 5 of the report.

The same three scripts screened the candidate coins BNB, DOGE, LINK, AVAX, ADA and SUI on 8 Dec (their tick sizes were added to `solxrp_signals.py` and `solxrp_simulate.py`; pass the symbols to `solxrp_analyze.py`). Results: `docs/strategies/new_coins_backtest_2026-12-08.md`.

The second batch (LTC, DOT, NEAR, APT, ARB, INJ, BCH; OP is refused by the bot's symbol check) and a trade anatomy are in `docs/strategies/coins_batch2_and_trade_anatomy_2026-12-08.md`. `coins_rank.py` ranks every coin x strategy row run through these scripts and estimates how many "keep" verdicts luck alone would give. `trade_anatomy.py collect` replays the live exits again (checked identical to the saved replay, which it does not rewrite) and keeps per-trade outcome, MFE/MAE and timing; `trade_anatomy.py report` prints the outcome, fee, excursion, timing, side and year tables.

## Execution costs, D-line docB section 2 alignment, and the blind-test gate

Research only. Nothing here touches live or demo execution.

**Cost model** (`execution_costs.py`): deterministic slippage and perpetual funding.
- Slippage is in basis points per side and always adverse. It applies to market entries,
  stop exits and other market exits (end of data). Resting limit entries (D-line retest) and
  target exits (reduce-only limits) fill at their price. `stop_multiplier` scales stop exits
  only (the strategy review suggests 2x on stops). The default in `ExecutionCosts` is 5 bps
  per side; 0 leaves every price unchanged.
- Funding settles every 8 hours (00:00, 08:00, 16:00 UTC) at a constant rate, or at the
  timestamps and rates of a funding series (Binance funding CSVs). A position pays a
  settlement when `entry < settlement <= exit`. A positive rate means longs pay and shorts
  receive. Each settlement is charged on the fraction still open, valued at the entry price,
  and returned as a cost in R. Rate 0 costs nothing.

**D-line study spec modes** (`dline_1m_study.py`, env `DLINE_SPEC`):
- `legacy` (default): the original one-year study, with the same trade results.
- `docb`: the rules docB section 2 describes. 0.06% taker on every entry (retest included),
  the live checks stored per leg (`docb.live_ok`: geometry, reward >= risk from the zone
  edge, fee rule), entry/exit times, and in `analyze1m.py` a "docB section 2 view" with
  30m+1h, the minimum-stop rule, one open position per coin per strategy, green months and
  per-coin net R.
- Costs in either mode: `SLIPPAGE_BPS`, `STOP_SLIPPAGE_MULT`, `FUNDING_DIR` or
  `FUNDING_RATE`. Each leg then also stores `slippage_r`, `funding_r`, `net_after_costs_r`.

```bash
DLINE_SPEC=docb SLIPPAGE_BPS=5 FUNDING_DIR=$D/funding PYTHONPATH=src .venv/bin/python \
  ../research/backtests/dline_1m_study.py $D/klines $D/klines1m $D/out/out1m_BTCUSDT.json BTCUSDT
```

**Blind-test gate** (`blind_test_gate.py`): `evaluate_blind_gate(rows, criteria)` checks
blind-period trades whose `net_r` is already net of fees, slippage and funding:
at least 50 trades, net expectancy >= +0.15R/trade, max drawdown (exit order) <= 20R
(placeholder bound, Sofien sets the real value), and no coin above 50% of total net profit.
It fails closed on an empty result. CLI: `python blind_test_gate.py trades.json`.

Tests: `cd backend && PYTHONPATH=src uv run pytest -q ../research/backtests/tests`

## Cost re-run, 29 Dec 2026 (`cost_rerun*.py`)

Results and commands: `results/2026-12-29-cost-rerun.md`. `cost_rerun_dline.py` runs the docB D-line
study in chunks; `cost_rerun.py` scores Nested 1h, D-line and SFP V05 with slippage and funding,
applies the blind gate and bootstraps drawdowns.
