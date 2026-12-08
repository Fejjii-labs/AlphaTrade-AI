import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { JournalDashboardDay } from "@/lib/api/types";

import { PnlCalendar } from "./PnlCalendar";

const day: JournalDashboardDay = {
  date: "2026-12-03",
  net_pnl: "15",
  trade_count: 2,
  wins: 1,
  losses: 1,
  breakeven: 0,
  win_rate: 0.5,
  trades: [
    {
      trade_id: "a1",
      coin: "ETH",
      direction: "long",
      strategy: "Nested",
      timeframe: "30m",
      result: "win",
      net_pnl: "20",
      r_multiple: "2.00",
    },
    { trade_id: "b2", coin: "SOL", direction: "short", timeframe: "15m", result: "loss", net_pnl: "-5" },
  ],
};

function renderCalendar(days: JournalDashboardDay[]) {
  render(
    <PnlCalendar
      month={{ year: 2026, month: 11 }}
      days={days}
      summary={null}
      onPrev={vi.fn()}
      onNext={vi.fn()}
      onToday={vi.fn()}
    />,
  );
}

describe("PnlCalendar day trades", () => {
  it("lists the day's trades with coin, side, strategy, P&L and R, each linking to the Journal", () => {
    renderCalendar([day]);
    const list = screen.getByTestId("calendar-day-trades-2026-12-03");
    const links = within(list).getAllByRole("link");
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveTextContent("ETH long · Nested 30m");
    expect(links[0]).toHaveTextContent("+2.00R");
    expect(links[0]).toHaveAttribute("href", "/journal?trade_id=a1");
    expect(links[1]).toHaveTextContent("SOL short · 15m");
    expect(links[1]).not.toHaveTextContent("R");
    // The cell can take keyboard focus so the list also opens without a mouse.
    expect(screen.getByTestId("calendar-day-2026-12-03")).toHaveAttribute("tabindex", "0");
  });

  it("shows no list for a day without trade details", () => {
    renderCalendar([{ ...day, trades: [] }]);
    expect(screen.queryByTestId("calendar-day-trades-2026-12-03")).not.toBeInTheDocument();
    expect(screen.getByTestId("calendar-day-2026-12-03")).toHaveAttribute("title");
  });
});
