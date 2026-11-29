import { describe, expect, it } from "vitest";

import type { JournalStatsBucket, JournalTradeStatsMetrics } from "./api/types";
import { coinOf, parseStrategyLabel, sortBuckets, totalsOf } from "./strategy-stats";

const bucket = (key: string, over: Partial<JournalTradeStatsMetrics>): JournalStatsBucket => ({
  key, label: key,
  metrics: { trade_count: 1, wins: 0, losses: 0, win_rate: null, net_pnl_total: null, ...over } as JournalTradeStatsMetrics,
});

describe("parseStrategyLabel", () => {
  it("reads the cleaned label format", () => {
    expect(parseStrategyLabel("D-line · BTC short · 30m")).toEqual({
      family: "D-line", coin: "BTC", direction: "Short", timeframe: "30m", name: "D-line · BTC short · 30m",
    });
    expect(parseStrategyLabel("Nested · TAO short · 15m (2)")).toMatchObject({
      family: "Nested", coin: "TAO", timeframe: "15m", name: "Nested · TAO short · 15m (2)",
    });
  });

  it("reads older names and drops their hash", () => {
    expect(parseStrategyLabel("D-line BTCUSDT short 30m c0b13a09802b")).toEqual({
      family: "D-line", coin: "BTC", direction: "Short", timeframe: "30m", name: "D-line · BTC short · 30m",
    });
    expect(parseStrategyLabel("SFP ETHUSDT long 1h 0123456789ab").name).toBe("SFP · ETH long · 1h");
  });

  it("puts anything else under Other without inventing parts", () => {
    expect(parseStrategyLabel("Manual demo test")).toEqual({
      family: "Other", coin: null, direction: null, timeframe: null, name: "Manual demo test",
    });
    expect(parseStrategyLabel("Breakout 1a2b3c4d5e6f").name).toBe("Breakout");
  });

  it("normalises coins", () => {
    expect(["BTCUSDT", "BTC-USDT", "btc", "ZEC-USDT-SWAP"].map(coinOf)).toEqual(["BTC", "BTC", "BTC", "ZEC"]);
  });
});

it("totals a group and sorts with missing values last", () => {
  const rows = [
    bucket("a", { trade_count: 3, wins: 2, losses: 1, win_rate: 2 / 3, net_pnl_total: "10" }),
    bucket("b", { trade_count: 2, wins: 0, losses: 2, win_rate: 0, net_pnl_total: "-4.5" }),
    bucket("c", { trade_count: 5 }),
  ];
  expect(totalsOf(rows)).toEqual({ trades: 10, winRate: 2 / 5, net: 5.5 });
  expect(totalsOf([bucket("c", {})]).net).toBeNull();
  expect(sortBuckets(rows, "net").map((b) => b.key)).toEqual(["a", "b", "c"]);
  expect(sortBuckets(rows, "trades").map((b) => b.key)).toEqual(["c", "a", "b"]);
  expect(sortBuckets(rows, "win").map((b) => b.key)).toEqual(["a", "b", "c"]);
});
