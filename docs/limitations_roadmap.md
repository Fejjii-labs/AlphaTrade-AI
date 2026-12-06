# Limitations and roadmap

Updated 6 December 2026.

## Honest limits today

| Area | Where it stands |
| --- | --- |
| **Bot results** | The bot trades a **demo account only**. It is net positive so far, but the sample is small and does not prove an edge yet. |
| **Real money** | The bot cannot trade real money. My real account is read through a separate read-only client, and the bot can never place an order there. |
| **Research** | 31 rule ideas tested, 0 passed. The locked holdout data has never been opened, because no idea has earned it yet. |
| **Strategies** | Three families (Nested continuation, D-line, SFP) on 5 markets. Two fast Nested timeframes failed their unseen-data test and are being rebuilt. |
| **AI agent** | Advice only: the model has no tools, and any action is a draft I confirm. Like any model, it can be wrong. |
| **Demo app** | Each visitor gets a private sandbox with synthetic sample data for 24 hours. The agent chat is switched off there for security and cost reasons, and the research lab is view-only. |
| **Market data** | Uses public exchange data, with a backup source if the main one blocks requests. Data outages can still pause the bot, and it then skips rather than guesses. |

## What's next

1. **Better entries.** Most losing trades never reach the first target, so entry rules are the research focus.
2. **Rebuild the fast Nested timeframes** from hand-marked charts, then re-test them on unseen data.
3. **More demo evidence** for every strategy before any change in how much it trades.
4. **Telegram trade instructions** (planned, not built yet): tell the bot to take a trade at my levels, with volume and momentum checks.
5. **Real money for the bot**, only once the stats validate each strategy, and only with my approval.

The bot trades a demo account. Not financial advice.
