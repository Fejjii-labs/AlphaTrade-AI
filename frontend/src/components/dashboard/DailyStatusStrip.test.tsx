import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { TradingLimitsOverview } from "@/lib/api/types";
import { demoLimits, sampleLimits } from "@/test/trading-limits-fixtures";

import { DailyStatusStrip } from "./DailyStatusStrip";

const open = { known: true, blocked: false };

function strip(data: TradingLimitsOverview | null, killSwitch = open, loading = false) {
  render(<DailyStatusStrip limits={{ loading, data }} killSwitch={killSwitch} alerts={<span>3 alerts</span>} />);
  return screen.getByTestId("dashboard-status-strip");
}

describe("DailyStatusStrip", () => {
  afterEach(cleanup);

  it("shows pause state, P&L in percent with dollars, budget use, source and alerts", () => {
    const section = strip(demoLimits);
    expect(screen.getByTestId("dashboard-strip-kill-switch")).toHaveTextContent("Not paused");
    expect(screen.getByTestId("dashboard-strip-pnl")).toHaveTextContent("Today −1.0% · −$1,272");
    const budget = screen.getByTestId("dashboard-strip-budget");
    expect(budget).toHaveTextContent("Daily budget used 20% of 5%");
    expect(budget.className).not.toMatch(/warning|danger/);
    expect(screen.getByTestId("dashboard-strip-source")).toHaveTextContent("BloFin demo · as of 14:28 UTC");
    expect(section).toHaveTextContent("3 alerts");
    expect(section).not.toHaveTextContent(/Locked|Loss limit reached/);
  });

  it("uses the warning colour only near the budget", () => {
    strip({ ...demoLimits, daily_loss_used_percent: "4.20" });
    const budget = screen.getByTestId("dashboard-strip-budget");
    expect(budget).toHaveTextContent("Daily budget used 84% of 5%");
    expect(budget.className).toMatch(/warning/);
    expect(budget).not.toHaveTextContent("No new trades today");
  });

  it("says no new trades today at the budget", () => {
    strip({ ...demoLimits, daily_loss_used_percent: "5.00", daily_budget_reached: true });
    const budget = screen.getByTestId("dashboard-strip-budget");
    expect(budget).toHaveTextContent("Daily budget used 100% of 5% · No new trades today");
    expect(budget.className).toMatch(/danger/);
    // The budget stops new trades; only the kill switch pauses trading.
    expect(screen.getByTestId("dashboard-strip-kill-switch")).toHaveTextContent("Not paused");
  });

  it("says Paused when the kill switch is on and never guesses an unknown one", () => {
    strip(demoLimits, { known: true, blocked: true });
    expect(screen.getByTestId("dashboard-strip-kill-switch")).toHaveTextContent("Paused");
    cleanup();
    strip(demoLimits, { known: false, blocked: false });
    expect(screen.getByTestId("dashboard-strip-kill-switch")).toHaveTextContent("Pause unknown");
  });

  it("says Unavailable instead of a wrong number", () => {
    const section = strip(null);
    expect(screen.getByTestId("dashboard-strip-pnl")).toHaveTextContent("Today Unavailable");
    expect(screen.getByTestId("dashboard-strip-budget")).toHaveTextContent("Daily budget: Unavailable");
    expect(section).not.toHaveTextContent(/0%|\$0/);
    cleanup();
    strip({ ...demoLimits, pnl_today: null, pnl_today_percent: null, day_start_equity: null });
    expect(screen.getByTestId("dashboard-strip-pnl")).toHaveTextContent("Today Unavailable");
    expect(screen.getByTestId("dashboard-strip-budget")).toHaveTextContent("Daily budget used 20% of 5%");
  });

  it("marks a stale equity reading", () => {
    strip({ ...demoLimits, equity_stale: true });
    const source = screen.getByTestId("dashboard-strip-source");
    expect(source).toHaveTextContent("as of 14:28 UTC (stale)");
    expect(source.className).toMatch(/warning/);
  });

  it("shows the guest demo the same strip, labelled as sample data", () => {
    strip(sampleLimits);
    expect(screen.getByTestId("dashboard-strip-pnl")).toHaveTextContent("Today −1.0% · −$1,272");
    expect(screen.getByTestId("dashboard-strip-budget")).toHaveTextContent("Daily budget used 20% of 5%");
    expect(screen.getByTestId("dashboard-strip-source")).toHaveTextContent("Sample data");
    expect(screen.getByTestId("dashboard-strip-source")).not.toHaveTextContent("BloFin");
  });

  it("shows a loading state without figures", () => {
    strip(null, open, true);
    expect(screen.getByTestId("dashboard-strip-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("dashboard-strip-pnl")).toBeNull();
  });
});
