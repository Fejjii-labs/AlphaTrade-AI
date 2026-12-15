import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/lib/api";

import { RealMoneyAccountCard } from "./RealMoneyAccountCard";

const OK = {
  available: true,
  read_status: "ok" as const,
  stale: false,
  stale_after_seconds: 600,
  last_attempt_at: "2026-12-01T14:05:00Z",
  last_failure_at: null,
  last_error: null,
};
const NEVER = {
  available: false,
  captured_at: null,
  total_equity_usd: null,
  balances: [],
  read_status: "never" as const,
  stale: false,
  stale_after_seconds: 600,
  last_attempt_at: null,
  last_failure_at: null,
  last_error: null,
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows BloFin's equity, balance, available and unrealized P&L with the read time", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    ...OK,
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
    ...OK,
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
    ...NEVER,
  });
  render(<RealMoneyAccountCard />);
  expect(await screen.findByText("No balance read yet")).toBeInTheDocument();
  expect(screen.queryByTestId("real-money-equity")).not.toBeInTheDocument();
  expect(screen.queryByTestId("real-money-account-warning")).not.toBeInTheDocument();
});

it("current figures carry no warning and say 'As of'", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({ ...OK, captured_at: "2026-12-01T14:05:00Z", total_equity_usd: "10", balances: [] });
  render(<RealMoneyAccountCard />);
  expect(await screen.findByTestId("real-money-equity")).toHaveTextContent("10.00");
  expect(screen.queryByTestId("real-money-account-warning")).not.toBeInTheDocument();
  expect(screen.getByTestId("real-money-account-figures")).toHaveAttribute("data-current", "true");
});

it("marks stale figures with a warning badge and never labels them current", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    ...OK,
    captured_at: "2026-12-01T14:05:00Z",
    total_equity_usd: "1234.56",
    balances: [],
    stale: true,
    stale_after_seconds: 600,
  });
  render(<RealMoneyAccountCard />);
  const warning = await screen.findByTestId("real-money-account-warning");
  expect(warning).toHaveAttribute("role", "alert");
  expect(warning).toHaveTextContent("Stale");
  expect(warning).toHaveTextContent("older than 10 minutes");
  expect(screen.getByTestId("real-money-account-as-of")).toHaveTextContent("Last good read");
  expect(screen.getByTestId("real-money-account-as-of")).not.toHaveTextContent(/^As of/);
  expect(screen.getByTestId("real-money-account-figures")).toHaveAttribute("data-current", "false");
  // The old figure is still shown, under the warning, not hidden or zeroed.
  expect(screen.getByTestId("real-money-equity")).toHaveTextContent("1,234.56");
});

it("says the last read failed, with a fixed reason, and keeps the last good figures marked", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    ...OK,
    captured_at: "2026-12-01T14:05:00Z",
    total_equity_usd: "1234.56",
    balances: [],
    read_status: "failed",
    last_attempt_at: "2026-12-01T14:10:00Z",
    last_failure_at: "2026-12-01T14:10:00Z",
    last_error: "key_refused",
  });
  render(<RealMoneyAccountCard />);
  const warning = await screen.findByTestId("real-money-account-warning");
  expect(warning).toHaveTextContent("Last read failed");
  expect(warning).toHaveTextContent("read-only key was refused");
  expect(screen.getByTestId("real-money-account-as-of")).toHaveTextContent("Last good read");
  expect(screen.getByTestId("real-money-account-figures")).toHaveAttribute("data-current", "false");
});

it("a failed first read shows the failure, not 'No balance read yet'", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    ...NEVER,
    read_status: "failed",
    last_attempt_at: "2026-12-01T14:10:00Z",
    last_failure_at: "2026-12-01T14:10:00Z",
    last_error: "venue_unavailable",
  });
  render(<RealMoneyAccountCard />);
  const warning = await screen.findByTestId("real-money-account-warning");
  expect(warning).toHaveTextContent("Last read failed");
  expect(warning).toHaveTextContent("BloFin was unavailable");
  expect(screen.queryByText("No balance read yet")).not.toBeInTheDocument();
  expect(screen.queryByTestId("real-money-equity")).not.toBeInTheDocument();
});

it("shows an error, not 'No balance read yet', when the request fails", async () => {
  vi.spyOn(api.journal, "liveAccount").mockRejectedValue(new Error("Server error"));
  render(<RealMoneyAccountCard />);
  const error = await screen.findByTestId("real-money-account-error");
  expect(error).toHaveAttribute("role", "alert");
  expect(error).toHaveTextContent("Couldn't load the balance");
  expect(screen.queryByText("No balance read yet")).not.toBeInTheDocument();
  expect(screen.queryByTestId("real-money-equity")).not.toBeInTheDocument();
});

it("formats the decimal strings without float precision loss", async () => {
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    ...OK,
    captured_at: "2026-12-01T14:05:00Z",
    total_equity_usd: "12345678901234567.89",
    balances: [
      { asset: "USDT", balance: "12345678901234567.89", available: null, equity: null, frozen: null, unrealized_pnl: "-12345678901234567.89" },
    ],
  });
  render(<RealMoneyAccountCard />);
  expect(await screen.findByTestId("real-money-equity")).toHaveTextContent("12,345,678,901,234,567.89");
  expect(screen.getByTestId("real-money-balance")).toHaveTextContent("12,345,678,901,234,567.89");
  expect(screen.getByTestId("real-money-unrealized")).toHaveTextContent("−12345678901234567.89");
});
