# Telegram control gate plan (7 Dec 2026)

Owner request: Sofien, 7 Dec 2026, relayed in the coordinator's task for this session
(his words, abridged by the coordinator):

> "When I say 'Watch SOL and LINK instead of TAO and HYPE,' the watcher will change two
> coins from its list. Then I tell him 'Whenever that coin hits that level, check volume,
> check everything, and take specific actions.' With plain English. I also want to be able
> to open trades and close trades through Telegram: 'close that trade at this level
> immediately', 'close that trade now', 'open a trade when it hits this level'. ...
> Telegram should be the gate between me and AlphaTrade so I can monitor and control
> trades, switch strategies for certain coins, what to watch, which coins, close open
> trades, and get notified when volume increases on a particular coin, when we hit
> support, resistance, all these things. Let's start working on it."

Earlier choices (same relay): **no confirmation step** (his message is the confirmation;
replies carry a one-tap Undo or Cancel where one makes sense), **plain English
understood** (deterministic grammar first, LLM fallback on), **latency matters most**.

"Let's start working on it" is relayed as the go to build; AGENTS.md "Plans" normally
waits for Griller GO, and that wait is skipped on the owner's word and recorded here, as
in `2026-12-06-telegram-trade-instructions.md`. Nothing is merged, deployed or switched
on by the agents. BloFin PRACTICE (demo) account only; the live read-only client never
gains an order path (`.cursor/rules/20-trading-safety.mdc`).

Base: `claude/telegram-trigger-orders` (PR #662, BloFin-held trigger orders), merged with
`main` once #662 lands.

## 0. Ownership (coordinator, 7 Dec 2026)

To go faster the work is split across agents, each on its own branch, each with new
intents in their own modules and a small registration hook in the shared router:

| Item | Branch | Agent |
| --- | --- | --- |
| Plan (this file), A1 any BloFin coin, A3 close / modify | `claude/telegram-control-gate*` | Claude Code (this plan) |
| A2 watchlist from Telegram, A5 status replies | `claude/tg-watchlist-status` | other agent |
| A4 alert-only watches | `claude/tg-alerts` | other agent |
| B per-coin strategy control | `claude/tg-strategy-control` | other agent |
| C exchange-data conditions | `claude/tg-market-conditions` | other agent |

Test policy for this batch (owner decision, relayed 7 Dec): targeted suites per PR
(`Full-Backend: false`); one full backend gate runs at the end on `main`.

## 1. What exists (verified in the repo, 7 Dec)

- **Inbound**: `TelegramPaperActivation` (`telegram_activation/controller.py`) checks the
  bound chat, then offers each update to the SFP spotter, then the trade-instruction
  handler, then the chat agent. The trade handler re-runs the agent's sender checks
  (binding, rate limit, replay receipt) per update. Long polling (R1) gives ~0.3 s receive.
- **Trade instructions** (`app/telegram_trade_instructions/`): grammar + LLM fallback,
  validation, governed demo executor (claim, sizing, ladder), BloFin WebSocket candle and
  book feed (`feed.py`, any instrument, REST backfill), structure take-profits
  (`levels.py`, BloFin 15m candles, any instrument), BloFin trigger orders (#662).
  The coin set is the fixed `TELEGRAM_TRADE_COINS` list (parser `claims` needs a listed
  coin). The governed snapshot reads `GET /api/v1/market/instruments?instId=` per call, so
  any BloFin instrument already sizes and sends; the fast path's warm reads cover the
  listed coins only and fall back to full reads for others.
- **Watchlist**: `WatcherWatchlistRepository` (DB, revisioned, `MAX_WATCHLIST_SLOTS=5`),
  edited without deploy; contract availability per venue from `market_contracts`
  (`ContractBook`, Binance exchangeInfo discovery, Bybit instruments-info adapter).
- **Ladder management is not tied to the watchlist**: `GovernedBloFinDemoLoop.reconcile_pending`
  selects execution commands of the governed demo account (plan venue `BLOFIN_DEMO`,
  policy `governed-blofin-demo/v1`), never the watchlist. A coin removed from the
  watchlist keeps its open trades managed.
- **Owner "Close now"** (`services/demo_close_requests.py`, `docs/plans/demo_owner_close.md`):
  a durable audit event on the trade's execution command; the next ladder step
  (`partial_exits/demo.py`, each Watcher paper cycle, ~15 s on staging) sends ONE
  reduce-only market close for the recorded remainder. Covers every open governed demo
  **ladder** trade, bot strategies and Telegram trades alike (both go through the same
  governed protocol since D1).
- **Stop moves**: `partial_exits/position.py` records `StopMove`s and refuses any that
  would widen (`apply_stop_move`), also on rebuild; the BloFin backup stop
  (`GOVERNED_DEMO_LADDER_BACKUP_STOP`) follows the current stop, only tightening.
- **Open positions** (`services/dashboard/open_positions.py`): bot rows (governed demo
  commands) and manual rows (the owner's own demo trades mirrored into the journal),
  with current stop, targets and P&L.
- **Migrations**: PR #601 holds the one open migration slot. Nothing in Phase A needs a
  new table: requests are audit events on the execution command, like the owner close.

## 2. Phase A

### A1. Trade any BloFin perpetual (this agent)

- `TELEGRAM_TRADE_ANY_COIN_ENABLED` (default `false`). Off: unchanged (`TELEGRAM_TRADE_COINS`).
- On: the coin set is `TELEGRAM_TRADE_COINS` plus every **live linear USDT perpetual**
  BloFin lists (`GET /api/v1/market/instruments`, public, the allowlisted **demo** host
  only, `assert_demo_host`), cached 10 min (`TELEGRAM_TRADE_COIN_CATALOG_TTL_SECONDS`), the
  last good list kept when a refresh fails, warmed when the Telegram runtime takes the
  lease. Unreadable and never read: listed coins only (fail closed to today's behaviour).
- A coin is accepted only when the catalog row is `state=live`, `instType=SWAP`,
  `contractType=linear`, quote `USDT`. The governed snapshot reads the instrument again
  at send (contract terms, tiers), so a coin delisted since the catalog read is refused
  by the existing preflight.
- Ticker words that are also common English words (`NOT`, `ME`, `ONE`, `DOG`, ...) count
  as a coin only when written in capitals or with a suffix (`NOTUSDT`, `not-perp`), so
  chat like "not now" never becomes an order on NOT.
- Prices, conditions and structure take-profits already use BloFin's own feed (WebSocket
  + REST backfill, any instrument); the fast path keeps its warm list and falls back to
  full reads for other coins (~1 s more). Sizing, risk, claim, caps unchanged.

### A2. Watchlist from Telegram (`claude/tg-watchlist-status`)

"watch SOL and LINK instead of TAO and HYPE", "what are you watching?". Uses
`WatcherWatchlistRepository` (revisioned, 5 slots). Each new coin must be a live
Binance USD-M perpetual and a Bybit USDT perpetual (market data + failover) and on
BloFin (A1 catalog). Reply with the new list and an **Undo** button (no confirmation).
Removed coins with open bot trades: still managed (section 1); the reply says so.
Edge cases: duplicates, more than 5, a coin not on all three venues, a revision race.

### A3. Close and modify from Telegram (this agent)

Flag `TELEGRAM_TRADE_CONTROL_ENABLED` (default `false`). Own module
`app/telegram_trade_control/`, registered through the router hook (section 4).

| Message | What happens |
| --- | --- |
| "close ETH now", "close my ETH trade", "exit ETH", "close all trades" | Owner close request (`request_demo_close`) on every open bot ladder trade on that coin (or all). Same path as the Bot page "Close now": the next ladder step sends one reduce-only market close. Reply: what was asked and that the bot closes it within one cycle; the trade's own close page follows. Idempotent (an open request is a no-op). |
| "close half of ETH", "close 50% ETH" | **Refused for now, with the reason.** A ladder's targets are sized for the whole position; a partial owner close would leave target legs larger than the remainder, and the close request lifecycle closes the whole remainder. Safe path (planned, needs owner OK): scale the pending legs proportionally in a new owner-partial step. The reply offers "close ETH now" or "move ETH stop to break-even". |
| "close ETH at 3,250" (level on the profit side) | A close-at-level request (audit event on the command). The ladder step checks the mark each cycle; once the mark reaches the level it records the owner close request and closes in the same step. Bot-watched, not resting on BloFin: a foreign reduce-only order would make the ladder hold (`unexplained_order`, position mismatch). |
| "close ETH at 3,050" (level on the stop side) | Same as moving the stop there (tighten only), so it **rests on BloFin** as the bot's backup stop and fills on touch even if the worker is down. The reply says so. |
| "move ETH stop to break-even", "ETH stop to BE" | Owner stop move request; the ladder step applies the bot's own break-even (entry + costs, to the tick) as a `StopMove`, then the backup stop tightens. |
| "move ETH stop to 3,120", "stop ETH 3120" | Same with a price. |

Stop rules (decided and documented): **Telegram only tightens.** A move looser than the
current stop is refused, even when asked explicitly ("loosen"); the ladder's durable state
refuses widening by design and widening risk is not a Telegram action. A stop at or past
the current price is refused at request time ("that would close it now; say 'close ETH
now'"). At step time a tightened stop already crossed closes the remainder (that is the
stop's job).

Owner's manual trades (not bot/Telegram): **read-only**. The reply says it is his own
BloFin trade and must be closed on BloFin. No safe path exists: the bot has no record or
client id for it, and closing it would be an account mutation outside the governed
protocol.

Non-ladder trades (stepped exits off: one attached TP/SL): refused with the reason; the
owner close exists only for ladder trades (same rule as the Bot page).

Every request: owner bound chat only (existing sender checks + the recipient must be an
owner of the governed demo organization), governed demo account only, demo partial exits
on (which requires the demo exchange mode and real trading off), audit events carrying
the Telegram update id (a replay records nothing twice). Runs under the kill switch and
loss lock (risk reduction), like the Bot page button.

### A4. Alert-only watches (`claude/tg-alerts`)

"tell me when SOL hits 145", "notify me when volume spikes on HYPE", "alert me at
support/resistance on BTC". Same feed (A1 coins). Proposed definitions: volume spike =
1m (or 5m) volume > 3x its 20-bar average; at support/resistance = price within 0.3% of
the nearest structure level from `levels.py`. One message per trigger with a cooldown;
expiry like instructions; `list` / `cancel` cover them.

### A5. Status answers (`claude/tg-watchlist-status`)

"what's open?", "P&L today?", "what are you watching?", "status": answered from the DB,
same numbers as the dashboard (`open_positions`), $ next to R; no trade.

## 3. Phase B (`claude/tg-strategy-control`)

"turn off Nested on HYPE", "use D-line on SOL": the Watcher strategy assignments
(`WatcherAssignmentService`, per symbol + strategy version, revisioned) are what the Bot
page grid edits. Reply + Undo; never changes risk numbers unless explicitly asked.

## 4. Phase C (`claude/tg-market-conditions`, plan only)

Extra conditions from exchange data: "only if funding is negative", "if open interest
rising", liquidations, long/short ratio, CVD. Perpetual evidence for Binance/Bybit
exists in `market_contracts` (funding, open interest, adapters); liquidations,
long/short ratio and CVD need new reads. Third-party signal sources: not started.

## 5. Router hook (shared, small)

`TelegramPaperActivation` gains `command_handlers` (a list, offered in order **before**
the trade-instruction handler, after the SFP spotter). Each handler implements
`claims_message(text)`, `handle_message(...)`, `is_callback(data)`,
`handle_callback(...)`. The controller runs the same sender checks for them (binding,
rate limit, replay receipt) and advances the cursor. The projection builds the list in
`app/telegram_control_registry.py`; each agent adds one entry. Order: control intents
first, because "close my ETH long at 3250" also reads as a trade to the trade grammar.

## 6. Latency

- Receive: long poll (~0.3 s). Parse: deterministic grammar, microseconds. Reply right
  after the audit write (one short DB transaction).
- Close now: the close goes out on the next ladder step (each Watcher paper cycle,
  ~15 s). A faster path (the Telegram runtime waking the ladder step for that command)
  is a follow-up; it must keep the one-close-at-a-time rule.
- Close at a stop-side level: rests on BloFin (backup stop), fills on touch.
- Close at a profit-side level: checked each ladder step (~15 s) against the mark.

## 7. Tests

Parser phrasings (many, including ambiguous ones that go to the chat agent: questions,
"should I close ETH?", "closing thoughts"), each command against fakes, safety refusals
(flag off, not owner, not demo, manual trade, non-ladder, loosen, stop past price, close
half), idempotency (replayed update, open request), coin catalog (live/suspended/not
linear/unreadable/English-word tickers), ladder step applying owner stop moves (tighten
only, rebuild consistency, break-even) and close-at-level. No real venue or Telegram calls.

## 8. Open decisions for Sofien

1. Close half: approve the proportional-leg design (new owner-partial step), or keep it
   refused?
2. Loosening a stop from Telegram: proposed never (tighten only).
3. Close at a profit-side level: bot-watched each cycle (~15 s) is proposed; a resting
   reduce-only limit on BloFin would need the ladder to adopt it as a target leg.
4. Any-coin trading: catalog coins are tradable with the same risk; confirm no extra cap
   for coins outside the bot's list.

## Deviations

- A3 ladder side (`claude/telegram-control-gate-ladder`): owner stop moves are stored as
  `position_exit_events` stop moves keyed `owner:<sequence>` with the existing
  `breakeven` / `trail` reasons, because that table's CHECK lists only those two and
  widening it is a migration (PR #601 holds the slot). The trade page says "Stop moved
  ... as you asked" from the key. A move is applied only when it tightens; a new move
  (owner or the bot's break-even) is always dated after the moves already recorded, so
  the durable rebuild never sees a widening whatever order fills are read in.
- Coordinator, 7 Dec: Telegram is going LLM-first (`claude/tg-conversation`, an intent
  registry). A3's Telegram side is therefore built as typed intent functions (coin,
  price, fraction; no free-text parsing inside), registered as tools, with only exact
  commands parsed locally.
