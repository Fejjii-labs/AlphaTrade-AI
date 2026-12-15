# Telegram exchange-data conditions

Owner request (Sofien, 7 Dec 2026): use exchange data in plain-English Telegram
instructions, for example "go long only if funding is negative and open interest
is rising". BloFin DEMO only, like every Telegram instruction; nothing here can
reach a live order path.

Flag: `TELEGRAM_MARKET_CONDITIONS_ENABLED` (default `false`). With the flag off, an
instruction that names a data condition is refused at arming with a plain reason
("Exchange-data conditions ... are switched off"); nothing is read from any
exchange. Refresh: `TELEGRAM_MARKET_CONDITIONS_REFRESH_SECONDS` (default 60,
30 to 300).

Code: `backend/src/app/telegram_trade_instructions/market_conditions.py` (typed
conditions, grammar, math, words; pure) and `market_data.py` (venue reads,
failover, cache, refresher). Hooks: `Conditions.data` (contracts), the
`ConditionMonitor` data gate, the executor's "now" check, and the reply texts.

## The conditions

Each condition is a typed `MarketCondition` value: `kind`, `comparator`,
`threshold`, a window (`window_minutes`, or `candles` + `timeframe`) and an
optional `coin` (None = the coin of the instruction carrying it). An LLM intent
(trade or alert) fills `LlmMarketCondition` (strict schema) and builds one with
`condition_from_llm`, which checks every field against the owner's own message:
the metric must be named in it, every number must be one the owner wrote (a
negative one with its minus sign), windows must be written in the message.

| Kind | Meaning | Comparators | Phrasings the grammar reads |
|---|---|---|---|
| `funding` | The current funding rate of the USDT perpetual, in percent per settlement (Binance `lastFundingRate`, Bybit `fundingRate`: the rate the exchange shows for the next settlement, not annualized). Binance `premiumIndex.lastFundingRate` is the current period's funding rate estimate (what will be charged at the next settlement), not the last settled one. | `below` / `above` a percent (-1% to 1%); "negative" = below 0, "positive" = above 0 | `if funding is negative`, `negative funding`, `funding above 0.01%`, `funding below -0.01%` |
| `open_interest_change` | Percent change of open interest (contracts, base coin) from the point `window` ago to the latest point, on the venue's 5-minute history. Without a threshold, any change in that direction counts. | `rising` / `falling`, optional minimum percent; window 5m to 12h in 5-minute steps (default 1h) | `open interest is rising`, `OI rising 2% over 4h`, `oi falling in the last 30 minutes`, `OI up 1% in 1h` |
| `long_short_ratio` | Accounts long divided by accounts short, all accounts on the venue (Binance global long/short account ratio; Bybit buy ratio / sell ratio), latest 5-minute point. | `below` / `above` a ratio (0 to 20) | `long/short ratio above 1.8`, `L/S ratio below 0.9`, `ls ratio above 1.2` |
| `cvd` | Buy/sell pressure: taker buy volume minus taker sell volume (base coin) summed over the last N **closed** candles (sum of `2 x taker buy - volume` per candle). Rising = net buying, falling = net selling. | `rising` / `falling`; 1 to 50 candles of 1m, 5m, 15m or 1h (default 3 x 5m) | `CVD rising`, `cvd falling over the last 4 15m candles`, `buy pressure`, `sell pressure building over 6 1h candles`, `buying pressure fading` |
| `liquidations` | **Not supported.** Neither Binance nor Bybit publishes a liquidation history over public REST; Binance's live liquidation stream sends at most one event per symbol per second (it drops the rest) and Bybit's needs a separate WebSocket. A count would be wrong, so the bot says so and arms nothing. | - | `large long liquidations ...` is answered "Liquidation conditions aren't supported ..." |

Several conditions combine with "and" (at most 4, each kind once). They work on
level instructions (watched by the bot, never rested on BloFin as a trigger) and
on "now" instructions (checked once, just before the entry). Candle conditions
("vol slows", "5m close above") still need a level. Third-party data sources are
out of scope.

## When they are checked

- **Levels**: at the same moments as the existing conditions, on each closed 1m
  candle (and the instruction's close timeframe), once the level and the candle
  conditions are met. The check reads the per-coin cache only; it never waits on
  the network on the feed thread. Any data condition that fails, or has no fresh
  data, means no entry on that close; the next close checks again.
- **"Now"**: one check right before the entry (`check_now`), reusing a snapshot
  under 20 s old that covers the conditions, else one read. If it does not hold,
  nothing is entered and the reply lists each condition with its value.
- **Replies**: the armed reply lists the data conditions in plain words ("Only if:
  funding is negative, open interest up at least 1% over the last 1h"). "Entered",
  "skipped" and "expired" messages add the last check: each condition with ✓/✗/?,
  the actual value and what was needed, and the venue and age of the data. When
  the level is reached but data alone holds the entry back for 15 minutes, the
  owner gets one "Waiting: ..." message with the values.

## Data source, freshness and failover

- **One venue per decision** (AT-ADR-068/153). A coin's snapshot is read whole
  from Binance USD-M (primary) or, when Binance is banned (418), rate limited (429,
  or the process gate or budget is closed) or unreachable, whole from Bybit linear
  (secondary). Values are never combined across venues; a Binance answer read
  before the failure is discarded. The venue follows `PERPETUAL_EVIDENCE_SOURCE` /
  `PERPETUAL_EVIDENCE_SECONDARY_SOURCE`: replay means no exchange data (refused);
  `bybit_usdt_perpetual` reads Bybit only.
- **Bybit has no buy/sell split** in its public candles, so CVD conditions are
  "not available" while on the failover venue (not met, the owner is told why).
- **Freshness (fail closed)**: the snapshot must be under 5 minutes old; funding
  under 5 minutes; open-interest and long/short points under 15 minutes; the last
  closed CVD candle within one timeframe plus 3 minutes. Missing history (for
  example a 2h window when the venue returned less) is "no answer", never a guess.
- **Why not the existing evidence fetchers**: `fetch_derivative_observation` reads
  the last *settled* funding rate (up to 8 hours old) and a single open-interest
  value without history, so it cannot answer "funding now" or "OI rising over 1h".
  The new reads reuse the same plumbing instead: `ReadOnlyHttpGetClient` (GET only,
  host and path allowlists), the process evidence pool's weight budget and ban
  pause, and the process Binance REST gate.

## Refresh rate and cost

The background thread reads only coins with an armed instruction that has a data
condition, every `TELEGRAM_MARKET_CONDITIONS_REFRESH_SECONDS` (60 s), and wakes
when a new one is armed (that coin alone is read at once; the other coins keep the
cadence). Reads are deduplicated per coin (50 instructions on ETH
cost the same as one) and spaced at least 0.5 s apart across all coins, so there
is no burst at a bar close or on many instructions.

Per coin and refresh, only for the kinds in use:

| Kind | Binance USD-M read | Weight | Bybit read |
|---|---|---|---|
| funding | `GET /fapi/v1/premiumIndex?symbol=` | 1 | `GET /v5/market/tickers` |
| open interest | `GET /futures/data/openInterestHist?period=5m&limit=<window/5+1>` | 1 (budgeted as 1) | `GET /v5/market/open-interest?intervalTime=5min` |
| long/short | `GET /futures/data/globalLongShortAccountRatio?period=5m&limit=1` | 1 (budgeted as 1) | `GET /v5/market/account-ratio?period=5min` |
| CVD | `GET /fapi/v1/klines?interval=<tf>&limit=<N+1>` | 1 (limit < 100) | not available |

Worst case with every kind on all six coins: 24 reads and 24 weight per minute,
about 1% of Binance's 2,400 per-minute IP limit and well inside the worker's
shared budget. Every Binance read is charged to the shared budget, paced by the
used-weight header, and refused before sending while the gate is closed. No API
key is used; all endpoints are public.

## Guest demo

The "Try the demo" sandbox has one sample instruction with data conditions
("long ETH @3150 sl 3090 only if funding is negative and OI rising 1% over 1h",
watching), and the sample Telegram exchange shows its reply and a "Waiting"
message with sample values, labelled as a simulation. The demo reads no exchange.
