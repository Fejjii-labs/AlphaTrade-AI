import type { CanonicalJournalTradeListItem } from "./api/types";

/** The lifecycle link is projected by execution, never accepted from a manual claim. */
export function isAlphaTradeBloFinExecution(
  trade: CanonicalJournalTradeListItem,
): boolean {
  return Boolean(
    /blofin/i.test(trade.exchange ?? "") &&
    ["manual_demo_test", "paper_execution"].includes(trade.source ?? "") &&
    trade.execution_lifecycle_id &&
    trade.entry_time &&
    !["planned", "cancelled"].includes(trade.status),
  );
}

/**
 * Trades page rows: bot executions, my mirrored BloFin demo trades and orders I placed from
 * the app. The list is already scoped to BloFin demo by the server (`venue=blofin_demo`):
 * bot trades record that venue on their plan, not in `exchange`, so `exchange` is not checked.
 */
export function isBloFinDemoTrade(trade: CanonicalJournalTradeListItem): boolean {
  if (!trade.entry_time || ["planned", "cancelled"].includes(trade.status)) return false;
  if (trade.source === "blofin_demo_manual") return true;
  return Boolean(
    ["manual_demo_test", "paper_execution"].includes(trade.source ?? "") && trade.execution_lifecycle_id,
  );
}
