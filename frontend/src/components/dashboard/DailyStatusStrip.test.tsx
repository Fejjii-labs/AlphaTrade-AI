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
    expect(budget).toHaveTextContent("Daily budget used 1% of 5%");
    expect(budget.className).not.toMatch(/warning|danger/);
    expect(screen.getByTestId("dashboard-strip-source")).toHaveTextContent("Practice account · as of 14:28 UTC");
    expect(section).toHaveTextContent("3 alerts");
    expect(section).not.toHaveTextContent(/Locked|Loss limit reached/);
  });

  it("warns once a full-size trade no longer fits, by the server's own rule", () => {
    strip({ ...demoLimits, daily_loss_used_percent: "4.20" });
    expect(screen.getByTestId("dashboard-strip-budget").className).not.toMatch(/warning|danger/);
    cleanup();
    strip({ ...demoLimits, daily_loss_used_percent: "4.20", room_for_full_trade: false });
    const budget = screen.getByTestId("dashboard-strip-budget");
    expect(budget).toHaveTextContent("Daily budget used 4.2% of 5% · No room for another full-size trade");
    expect(budget.className).toMatch(/warning/);
    expect(budget).not.toHaveTextContent("No new trades today");
  });

  it("says No practice account linked and keeps the paper badges outside the bot's workspace", () => {
    const summary = {
      available: true,
      pending: false,
      data: {
        daily_discipline: {
          discipline_status: "calm",
          loss_lock_active: false,
          overtrading_warning_active: true,
          green_day_protection_active: false,
        },
      },
    } as unknown as Parameters<typeof DailyStatusStrip>[0]["summary"];
    render(
      <DailyStatusStrip
        limits={{ loading: false, data: { ...demoLimits, risk_model: "legacy", practice_account_linked: false } }}
        summary={summary}
        killSwitch={open}
      />,
    );
    expect(screen.getByTestId("dashboard-strip-no-practice")).toHaveTextContent("No practice account linked");
    expect(screen.getByTestId("dashboard-strip-discipline")).toHaveTextContent("Calm");
    expect(screen.getByTestId("dashboard-status-strip")).toHaveTextContent("Overtrading warning");
    expect(screen.queryByTestId("dashboard-strip-budget")).toBeNull();
  });

  it("says no new trades today at the budget", () => {
    strip({ ...demoLimits, daily_loss_used_percent: "5.00", daily_budget_reached: true });
    const budget = screen.getByTestId("dashboard-strip-budget");
    expect(budget).toHaveTextContent("Daily budget used 5% of 5% · No new trades today");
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
    expect(screen.getByTestId("dashboard-strip-budget")).toHaveTextContent("Daily budget used 1% of 5%");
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
    expect(screen.getByTestId("dashboard-strip-budget")).toHaveTextContent("Daily budget used 1% of 5%");
    expect(screen.getByTestId("dashboard-strip-source")).toHaveTextContent("Sample data");
    expect(screen.getByTestId("dashboard-strip-source")).not.toHaveTextContent("BloFin");
  });

  it("shows a loading state without figures", () => {
    strip(null, open, true);
    expect(screen.getByTestId("dashboard-strip-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("dashboard-strip-pnl")).toBeNull();
  });
});
