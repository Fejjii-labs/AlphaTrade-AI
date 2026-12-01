import type { CanonicalJournalTradeListItem } from "./api/types";

/**
 * Which account a trade list or stats view is about. `demo` (the default everywhere) is the
 * BloFin demo account plus the bot. `real_money` is the read-only mirror of the owner's hand
 * trades on the live BloFin account. The server never mixes them.
 */
export type JournalAccount = "demo" | "real_money";

export const DEFAULT_JOURNAL_ACCOUNT: JournalAccount = "demo";

export const JOURNAL_ACCOUNT_OPTIONS: ReadonlyArray<{ value: JournalAccount; label: string }> = [
  { value: "demo", label: "Demo (bot + manual)" },
  { value: "real_money", label: "Real money (manual)" },
];

/** Source of the live read-only mirror's rows. */
export const REAL_MONEY_SOURCE = "blofin_live_manual" as const;

/** Reads the `account` URL param. Anything unknown falls back to the demo view. */
export function parseJournalAccount(value: string | null | undefined): JournalAccount {
  return value === "real_money" ? "real_money" : DEFAULT_JOURNAL_ACCOUNT;
}

export function isRealMoneyTrade(trade: Pick<CanonicalJournalTradeListItem, "source">): boolean {
  return trade.source === REAL_MONEY_SOURCE;
}
