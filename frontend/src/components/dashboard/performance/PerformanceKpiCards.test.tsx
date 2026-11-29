import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import type { JournalDashboardSummary } from "@/lib/api/types";

import { KPI_HELP, PerformanceKpiCards } from "./PerformanceKpiCards";

const summary = (trade_count: number) =>
  ({ trade_count, wins: 1, losses: 1, breakeven: 0, win_rate: 0.5, net_pnl: "5", expectancy: "2.5", profit_factor: 1.5, win_loss_ratio: 1.5 }) as JournalDashboardSummary;

afterEach(cleanup);

it("explains every figure behind an accessible i button that opens on tap", () => {
  render(<PerformanceKpiCards summary={summary(40)} />);
  for (const label of ["Net P&L", "Expectancy", "Profit factor", "Trade win %", "Day win %", "Avg win / avg loss"]) {
    expect(screen.getByRole("button", { name: `What is ${label}?` })).toHaveAttribute("aria-expanded", "false");
  }
  const button = screen.getByRole("button", { name: "What is Profit factor?" });
  fireEvent.click(button);
  expect(screen.getByRole("tooltip")).toHaveTextContent(KPI_HELP.profitFactor);
  expect(button).toHaveAttribute("aria-expanded", "true");
  fireEvent.keyDown(button, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  fireEvent.click(button);
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(screen.queryByTestId("performance-small-sample")).not.toBeInTheDocument();
});

it("warns when there are fewer than 30 closed trades", () => {
  render(<PerformanceKpiCards summary={summary(7)} />);
  expect(screen.getByTestId("performance-small-sample")).toHaveTextContent(
    "Small sample: fewer than 30 closed trades, so treat these numbers with caution.",
  );
  cleanup();
  render(<PerformanceKpiCards summary={summary(0)} />);
  expect(screen.queryByTestId("performance-small-sample")).not.toBeInTheDocument();
});
