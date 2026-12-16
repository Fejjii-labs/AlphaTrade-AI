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

it("adds liquidation and lost-full-margin cards and a net P&L line without both, only when counts are above 0", () => {
  render(
    <PerformanceKpiCards
      summary={{
        ...summary(40),
        net_pnl: "-9000",
        liquidation_count: 4,
        liquidation_net_pnl: "-8500",
        full_margin_loss_count: 2,
        full_margin_loss_net_pnl: "-500",
        net_pnl_excluding_liquidations: "120",
      }}
    />,
  );
  expect(screen.getByTestId("kpi-liquidations")).toHaveTextContent("4");
  expect(screen.getByTestId("kpi-liquidations")).toHaveTextContent(/[-−]8500/);
  expect(screen.getByTestId("kpi-full-margin-loss")).toHaveTextContent("2");
  expect(screen.getByTestId("kpi-full-margin-loss")).toHaveTextContent(/[-−]500/);
  expect(screen.getByTestId("kpi-net-pnl")).toHaveTextContent(/[-−]9000/);
  expect(screen.getByTestId("kpi-net-pnl-excl-liquidations")).toHaveTextContent("excl. both");
  expect(screen.getByTestId("kpi-win-rate")).toHaveTextContent("50.0%");
  cleanup();
  render(<PerformanceKpiCards summary={{ ...summary(40), liquidation_count: 0 }} />);
  expect(screen.queryByTestId("kpi-liquidations")).not.toBeInTheDocument();
  expect(screen.queryByTestId("kpi-full-margin-loss")).not.toBeInTheDocument();
  expect(screen.queryByTestId("kpi-net-pnl-excl-liquidations")).not.toBeInTheDocument();
});
