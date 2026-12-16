# Telegram as a conversation

Flag: `TELEGRAM_CONVERSATION_ENABLED` (default off). Needs
`TELEGRAM_TRADE_INSTRUCTIONS_ENABLED`; the Telegram runtime, the bound owner chat
and the BloFin demo executor are the same as for trade instructions
(`docs/plans/2026-12-06-telegram-trade-instructions.md`). Demo account only.

The owner writes the way people talk. The bot reads what they mean, acts, or asks
one short question. With the flag on, the old paper-agent chat reply no longer
answers the owner chat. SFP spotter buttons and the Cancel/Undo callbacks work as
before.

## Routing

Every text message from the bound owner chat goes to `ConversationRouter`
(`backend/src/app/telegram_conversation/router.py`):

1. **Fast path, no model call.** The grammar in `telegram_trade_instructions/parser.py`
   claims only unambiguous exact commands: `list`, `cancel all`, `cancel <coin>` and a
   fully specified order such as `long ETH now sl 1467`. They run at once.
2. **Brain.** Everything else, and any fast-path parse error (for example
   "long ETH now, stop at 1467", which the grammar misreads), goes to one model call:
   `ModelRouter`, fast tier `LLM_TIER_B_MODEL`, prompt
   `backend/prompts/telegram_conversation.txt`. It returns a structured decision:
   `execute` (an intent with arguments), `ask` (a clarifying question), `answer`
   (from the snapshot) or `chat`.
3. The decision is a proposal. The handler checks it against the owner's own words
   and builds **typed objects** (`TradeInstruction`, `CancelCommand`, `ListCommand`)
   that go through the same validators, risk claim and executor as a typed command
   (`TradeInstructionInbound.run_outcome`). Model text is never run.

Anything that does not parse, names an unknown intent, carries unknown or invalid
arguments or an unavailable model does nothing; the owner gets a short reply and the
exact commands keep working.

### Stale, forwarded and kill-switch-queued orders (audit TG4-01/TG4-04)

An order (open, close, partial close, move stop, cancel), on the conversation, the
exact trade-control commands or the legacy instruction grammar, runs only when its
Telegram `message.date` is at most `TELEGRAM_ORDER_MAX_AGE_SECONDS` (default 120) before
server UTC now, it is not forwarded or edited, and it was sent after the latest kill switch
release (`kill_switch_states.deactivated_at`, or the moment the Telegram runtime saw its
switch go off). Otherwise nothing runs: the owner gets a plain reason, the refusal is
logged as `telegram_order_refused` and the update is not retried. A missing date or an
unreadable release refuses too. The sender checks (binding, allowlist, rate limit) run
first, unchanged. Questions are still answered. A pending question asked before the
latest release is dropped, and an armed level order received before it is cancelled
(never resumed or triggered) and the owner is told. `edited_message` updates are not
subscribed to and are rejected by the parser. Code: `telegram_activation/order_gate.py`.

## The brain never invents a price

`intents.handle_trade` accepts a field only when the owner's words back it:

- the coin (spoken names such as "ethereum", "ether", "bitcoin", "solana" count) and
  the side (long/buy, short/sell) must be in the owner's text;
- `now` needs a now-word ("now", "right away", "market"); a level needs a price the
  owner wrote; numbers like `1.5k` and `1,467` are read;
- a stop is a price the owner wrote (a number not next to a percent sign), a percent
  the owner wrote with "%" or "percent" next to it (resolved from the current price,
  rounded to the coin's tick toward the entry, and quoted: "Stop at 1,477.5 (1.5% below
  ETH now)."), or a described stop, only when the owner wrote swing, low, high,
  structure, support or resistance: the bot's chart code (`StructureLevels.stop_level`,
  the last confirmed swing low or high) gives the level and the stop sits one tick
  beyond it, quoted before acting. The half-risk 0.5 is usable for the risk field only;
- no stop at all is a question, never a default:
  "ETH long now, where should the stop go? E.g. 1,477.5 (1.5% below) or below the
  last swing low at 1,452". The example numbers are written by code and kept apart from
  the model's arguments (the model never sees or writes them); they count only when the
  owner's very next message is a plain yes ("yes", "ok", "do it", "the first one",
  "the swing one"), not negated ("no, not that" is not a yes);
- a question ("should I...?", "what do you think"), a musing ("maybe", "thinking
  about") or a negation ("not now", "don't") never places anything. If everything checks
  out the bot asks "Do you want me to place it?"; a plain yes then places what code
  stored, not what the model echoes;
- cancel: coins are read from the current message only and the owner's coin beats the
  model's; "all" only when not negated ("not all of them"); "that" resolves only to the
  single open target, else the bot asks which; "forget it" / "never mind" drop the
  pending question and cancel nothing (the `abandon` intent).

A model reply that quotes a number (small ones too) found neither in the snapshot nor
in the conversation is replaced by the plain facts.

## Conversation state

`telegram_conversation_state` (one row per bot and chat, migrations
`c6tgconversation001` and `c10tgmemory001`): the last 10 turns, one pending
clarification (the intent, the arguments understood so far, the owner's words they came
from, expiring after 15 minutes), the owner (`user_id`) and a revision (`version`). A
pending question is dropped when the owner starts a new request (a different side or
coin), on any turn that is not an answer to it, or when it expires; it counts only while
it is the bot's last message. "1467" as a reply completes the pending trade because the
brain gets the pending question and the earlier words are still valid grounding.

Deploy: `c10tgmemory001` **clears** every existing row (turns, pending, legacy replay
window) instead of migrating it; owner decision, Sofien 2026-12-15. Legacy rows have no
owner and no `trade_ids`, so they could never be shown anyway. `c9tgreplay001` runs first
and copies the legacy replay window into the ledger. The downgrade clears the rows as well
before dropping `version` and `user_id`.

Replays: every owner update, on the conversational and the legacy instruction path, is
first claimed in `telegram_update_replay_ledger` (`c9tgreplay001`; key bot, chat, update
id; insert-only; `INSERT ... ON CONFLICT DO NOTHING`). A duplicate gets no reply, no model
call and no action. The claim reserves the instruction id an instruction row for that
update must use. The ledger survives the fresh-start purge and is pruned by age only
(claims older than 7 days, by the Telegram runtime lease holder, whatever the
conversation flag says). The old `recent_update_ids` window is no longer read.
The instruction table retains `uq_telegram_trade_instructions_update` on
`(bot_id, telegram_update_id)`. If a replay reaches the instruction insert while its
original row still exists, including after ledger pruning, the handler skips the reply
and trade action.

Concurrent saves: a save appends only the turns of its own update to the stored tail,
under a row lock, and bumps the revision; a save from a stale load keeps its turns but
clears pending. A message that answers a pending question by acting consumes it
atomically first, so two messages can never both act on one question (the second is
asked to restate).

Trade references: each turn stores `trade_ids`, typed server ids
(`{"kind": "journal_trade" | "telegram_instruction", "id": ...}`) from instruction rows,
snapshot facts and trade-control results, never from model output; `[]` marks an
independent turn. On every read, a turn whose references no longer exist in the owner's
organization (instructions: and owner), or a legacy turn without `trade_ids`, is left
out. A chat re-linked to another user starts with an empty memory. The fresh-start
purge sanitizes this table in the same transaction (pending cleared, legacy and
erased-trade turns dropped), see `backend/scripts/fresh_start_purge.py`.

## Snapshot

Each brain call carries a compact, read-only snapshot: armed instructions, open demo
(practice account) trades, watched coins, current prices of mentioned and open coins, kill switch and
daily loss limit state. It lets the owner ask "how's my ETH trade?" or say "cancel
that". Each source is best effort and left out when it fails.

## Intent registry

`telegram_conversation/registry.py`. An intent is `IntentSpec(name, description,
args_model, handler, args_hint)`:

- `args_model`: a pydantic model with `extra="forbid"`; `args_json` from the brain
  is validated against it.
- `handler(ctx: IntentContext, args) -> IntentOutcome`: `ctx.grounding` is the
  owner's words in play (use it to check every coin, side and number),
  `ctx.services` reaches the pipeline (`run`), prices and the chart. Return
  `IntentOutcome(kind="done", reply=...)`, or `kind="ask"` with `pending_args` to keep
  a partly built intent. Build typed objects and run them through the existing
  validator/executor; never splice model text into a command.
- `description` and `args_hint` are rendered into the prompt (`{{INTENTS}}`).

Today: `trade` (with exchange-data `data_conditions`, checked by
`market_conditions.condition_from_llm` against the owner's words), `list`, `cancel`,
`abandon`, plus each sibling feature's intents, registered only when its flag is on
(`ConversationFeatures.from_settings`, `intents._register_feature_intents`, handlers in
`features.py`): `create_alert` (alerts), `watchlist_replace` / `watchlist_add` /
`watchlist_remove` and `status` (watchlist/status commands), `strategy_control` /
`strategy_status` (strategy control). Close/modify intents (`close_trade`,
`close_trade_at_level`, `move_stop`) register when `TELEGRAM_TRADE_CONTROL_ENABLED` is on
(`intents._register_position_intents`, handlers in `position_intents.py`). They run the trade
control service's own typed intents; the coin must be named in the current message or be the
single open bot trade, "all" must be written and not negated, prices are numbers the owner
wrote, and a question or musing only asks "Do you want me to do it?".

**Routing.** Each feature's exact-command fast path runs before the brain, only when its
flag is on: alert commands and `list` / `cancel [alerts|trades|<coin>]` / full orders in
`ConversationRouter._fast_path`; watchlist/status commands (the controller offers them
first) and strategy commands (the controller offers them before the conversation when it is
attached) to their own hooks, with their own Undo. Free-form wording reaches the brain and
the registered intent. Every one of those handlers checks its fields against the owner's
words, drops or asks about anything unwritten, and turns a question or musing into "Do you
want me to do it?" (only a plain yes to that question runs what code stored).

**Prompt provenance.** The system prompt sent is the file body with the registered
intents rendered in. `ModelRouter` records the SHA-256 of that exact text on
`ModelCallAttempt.system_prompt_sha256`; instruction rows made by the brain carry the
same id, version and hash. Bump `# version` in the prompt file whenever the body or a
registered description changes; `test_prompt_text_is_pinned_so_a_change_forces_a_version_bump`
pins the rendered hash and fails until you do.

## Latency and logs

The fast path makes no model call. The brain uses the fast tier. Stage timings
(`fast_path`, `snapshot`, `brain`, `handler`, then the instruction stages down to
`replied`) are logged as `telegram_conversation_latency` and stored on instruction
rows.

## Demo parity

Telegram-only; no app screen. The flag is off by default and nothing changes for the
guest demo.
