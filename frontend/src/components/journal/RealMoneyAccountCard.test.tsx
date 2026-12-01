import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/lib/api";

import { RealMoneyAccountCard } from "./RealMoneyAccountCard";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows BloFin's equity, balance, available and unrealized P&L with the read time", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    available: true,
    captured_at: "2026-12-01T14:05:00Z",
    total_equity_usd: "1234.56",
    balances: [
      { asset: "USDT", balance: "1200", available: "1100.25", equity: "1230.5", frozen: "99.75", unrealized_pnl: "-30.5" },
    ],
  });
  render(<RealMoneyAccountCard />);
  expect(await screen.findByTestId("real-money-equity")).toHaveTextContent("1,234.56");
  expect(screen.getByTestId("real-money-balance")).toHaveTextContent("1,200.00");
  expect(screen.getByTestId("real-money-available")).toHaveTextContent("1,100.25");
  expect(screen.getByTestId("real-money-unrealized")).toHaveTextContent("−30.50");
  expect(screen.getByTestId("real-money-unrealized")).toHaveClass("text-negative");
  expect(screen.getByTestId("real-money-account-as-of")).toHaveTextContent("As of");
  expect(screen.getByTestId("real-money-badge")).toBeInTheDocument();
});

it("shows a dash, not zero, for a figure BloFin did not report", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    available: true,
    captured_at: "2026-12-01T14:05:00Z",
    total_equity_usd: null,
    balances: [{ asset: "USDT", balance: "5", available: null, equity: null, frozen: null, unrealized_pnl: null }],
  });
  render(<RealMoneyAccountCard />);
  expect(await screen.findByTestId("real-money-equity")).toHaveTextContent("—");
  expect(screen.getByTestId("real-money-available")).not.toHaveTextContent("0");
});

it("says no balance was read yet before the first cycle", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    available: false, captured_at: null, total_equity_usd: null, balances: [],
  });
  render(<RealMoneyAccountCard />);
  expect(await screen.findByText("No balance read yet")).toBeInTheDocument();
  expect(screen.queryByTestId("real-money-equity")).not.toBeInTheDocument();
});
