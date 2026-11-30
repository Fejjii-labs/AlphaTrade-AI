import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import type { JournalStatsBucket, JournalTradeStatsMetrics } from "@/lib/api/types";

import { TradeStats } from "./TradeStats";

const metrics = (over: Partial<JournalTradeStatsMetrics>) =>
  ({ trade_count: 1, wins: 1, losses: 0, breakeven: 0, win_rate: 1, net_pnl_total: "1", profit_factor: null, average_r: null, ...over }) as JournalTradeStatsMetrics;
const bucket = (label: string, over: Partial<JournalTradeStatsMetrics>): JournalStatsBucket => ({ key: label, label, metrics: metrics(over) });

const strategies = [
  bucket("D-line BTCUSDT short 30m c0b13a09802b", { trade_count: 2, wins: 1, losses: 1, win_rate: 0.5, net_pnl_total: "-6" }),
  bucket("D-line · ETH long · 1h", { trade_count: 3, wins: 3, losses: 0, win_rate: 1, net_pnl_total: "12" }),
  bucket("Nested · TAO short · 15m", { trade_count: 1, wins: 0, losses: 1, win_rate: 0, net_pnl_total: "-2" }),
  bucket("Manual demo test", { trade_count: 1, wins: 1, losses: 0, win_rate: 1, net_pnl_total: "3" }),
];

beforeEach(() => {
  vi.spyOn(api.journal, "statistics").mockImplementation(async (query) => ({
    overall: metrics({ trade_count: 7 }),
    buckets: query?.group_by === "symbol"
      ? [bucket("BTCUSDT", { trade_count: 2 }), bucket("ETHUSDT", { trade_count: 3 })]
      : query?.group_by === "source" ? [{ ...bucket("Bot", {}), key: "paper_execution" }] : strategies,
  }) as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("groups strategies by family with totals, collapsed until opened", async () => {
  render(<TradeStats />);
  const byStrategy = within(await screen.findByRole("region", { name: "By strategy" }));
  const dline = byStrategy.getByRole("button", { name: /D-line/ });
  expect(dline).toHaveAttribute("aria-expanded", "false");
  expect(dline).toHaveTextContent("5 trades · 80.0% win");
  expect(dline).toHaveTextContent("+6.00");
  expect(byStrategy.getByRole("button", { name: /Nested/ })).toHaveTextContent("-2.00");
  expect(byStrategy.getByRole("button", { name: /Other/ })).toBeInTheDocument();
  expect(byStrategy.queryByText("D-line · BTC short · 30m")).not.toBeInTheDocument();
  fireEvent.click(dline);
  expect(dline).toHaveAttribute("aria-expanded", "true");
  // Highest net P&L first; no hash in the name.
  expect(byStrategy.getAllByText(/^D-line · /).map((n) => n.textContent)).toEqual(["D-line · ETH long · 1h", "D-line · BTC short · 30m"]);
  expect(screen.queryByText(/c0b13a09802b/)).not.toBeInTheDocument();
});

it("filters by family, coin, timeframe and direction, and sorts", async () => {
  render(<TradeStats />);
  const byStrategy = within(await screen.findByRole("region", { name: "By strategy" }));
  fireEvent.change(screen.getByRole("combobox", { name: "Direction" }), { target: { value: "Short" } });
  expect(byStrategy.getByRole("button", { name: /D-line/ })).toHaveTextContent("2 trades");
  expect(byStrategy.queryByRole("button", { name: /Other/ })).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "Family" }), { target: { value: "Nested" } });
  expect(byStrategy.queryByRole("button", { name: /D-line/ })).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "Timeframe" }), { target: { value: "1h" } });
  expect(byStrategy.getByText("No strategies match these filters.")).toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "Family" }), { target: { value: "" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Timeframe" }), { target: { value: "" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Direction" }), { target: { value: "" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Coin" }), { target: { value: "ETH" } });
  expect(byStrategy.getAllByRole("button")).toHaveLength(1);
  const bySymbol = within(screen.getByRole("region", { name: "By symbol" }));
  fireEvent.click(bySymbol.getByRole("button", { name: /By symbol/ }));
  expect(bySymbol.getByText("ETHUSDT")).toBeInTheDocument();
  expect(bySymbol.queryByText("BTCUSDT")).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "Coin" }), { target: { value: "" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Sort by" }), { target: { value: "trades" } });
  expect(bySymbol.getAllByText(/USDT$/).map((n) => n.textContent)).toEqual(["ETHUSDT", "BTCUSDT"]);
});
