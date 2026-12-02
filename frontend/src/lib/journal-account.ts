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

/** `exit_reason` the mirror writes on a liquidated close (see docs/blofin_live_manual_journal.md). */
export const LIQUIDATION_EXIT_REASON = "liquidation" as const;

/** `exit_reason` the mirror writes when the final close lost the whole margin without a liquidation. */
export const FULL_MARGIN_LOSS_EXIT_REASON = "full_margin_loss" as const;

export function isFullMarginLossTrade(trade: Pick<CanonicalJournalTradeListItem, "exit_reason">): boolean {
  return trade.exit_reason === FULL_MARGIN_LOSS_EXIT_REASON;
}

export function isLiquidatedTrade(trade: Pick<CanonicalJournalTradeListItem, "exit_reason">): boolean {
  return trade.exit_reason === LIQUIDATION_EXIT_REASON;
}

export function isRealMoneyTrade(trade: Pick<CanonicalJournalTradeListItem, "source">): boolean {
  return trade.source === REAL_MONEY_SOURCE;
}

/**
 * Account tab shown on Dashboard and Trades. `demo` is my own trades on the BloFin demo
 * account, `bot` is the bot's trades, `real_money` is my live BloFin trades (read-only mirror).
 */
export type AccountView = "demo" | "bot" | "real_money";

export const DEFAULT_ACCOUNT_VIEW: AccountView = "bot";

export const ACCOUNT_VIEW_OPTIONS: ReadonlyArray<{ value: AccountView; label: string }> = [
  { value: "demo", label: "Demo" },
  { value: "bot", label: "Bot" },
  { value: "real_money", label: "Real money" },
];

const STORAGE_KEY = "alphatrade.account-view";

export function isAccountView(value: unknown): value is AccountView {
  return value === "demo" || value === "bot" || value === "real_money";
}

/** The last tab this browser used; the default when nothing (or nothing valid) is stored. */
export function storedAccountView(): AccountView {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return isAccountView(value) ? value : DEFAULT_ACCOUNT_VIEW;
  } catch {
    return DEFAULT_ACCOUNT_VIEW;
  }
}

export function rememberAccountView(view: AccountView): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, view);
  } catch {
    /* storage unavailable: the tab still works for this page */
  }
}

/** The `account` URL param wins; otherwise the remembered tab. */
export function accountViewFrom(param: string | null): AccountView {
  return isAccountView(param) ? param : storedAccountView();
}
