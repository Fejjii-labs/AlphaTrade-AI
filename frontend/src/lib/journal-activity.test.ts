import { expect, it } from "vitest";

import type { CanonicalJournalTradeListItem } from "./api/types";
import { isBloFinDemoTrade } from "./journal-activity";

const trade = (over: Partial<CanonicalJournalTradeListItem>): CanonicalJournalTradeListItem => ({
  id: "t", symbol: "BTCUSDT", timeframe: "15m", direction: "long", status: "closed", result: "win",
  source: "paper_execution", exchange: null, execution_lifecycle_id: "life",
  entry_time: "2026-11-01T10:00:00Z", ...over,
});

it("keeps governed bot trades even though they record no exchange", () => {
  expect(isBloFinDemoTrade(trade({}))).toBe(true);
  expect(isBloFinDemoTrade(trade({ source: "manual_demo_test" }))).toBe(true);
  expect(isBloFinDemoTrade(trade({ source: "blofin_demo_manual", execution_lifecycle_id: null }))).toBe(true);
});

it("drops trades that never executed", () => {
  expect(isBloFinDemoTrade(trade({ execution_lifecycle_id: null }))).toBe(false);
  expect(isBloFinDemoTrade(trade({ entry_time: null }))).toBe(false);
  expect(isBloFinDemoTrade(trade({ status: "planned" }))).toBe(false);
  expect(isBloFinDemoTrade(trade({ status: "cancelled", source: "blofin_demo_manual" }))).toBe(false);
  expect(isBloFinDemoTrade(trade({ source: "backtest" }))).toBe(false);
});
