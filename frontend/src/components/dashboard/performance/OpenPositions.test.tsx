import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { ApiError } from "@/lib/api/client";
import {
  openPositionsApi,
  type DashboardOpenPositions,
  type OpenPosition,
} from "@/lib/api/dashboard-open-positions";
import { expectNoIdentifiers } from "@/test/no-identifiers";

import {
  OPEN_POSITIONS_MAX_BACKOFF_MS,
  OPEN_POSITIONS_REFRESH_MS,
  OpenPositions,
  formatDollars,
  formatTimeOpen,
  priceSourceText,
} from "./OpenPositions";

vi.mock("@/lib/api/dashboard-open-positions", () => ({ openPositionsApi: { latest: vi.fn() } }));
vi.mock("@/lib/api", () => ({
  api: { autonomous: { demoTrades: vi.fn(), closeDemoTrade: vi.fn(), closeAllDemoTrades: vi.fn() } },
}));
const latest = vi.mocked(openPositionsApi.latest);

const NOW = Date.parse("2026-12-06T12:00:00Z");

const bot: OpenPosition = {
  trade_id: "5f0c1c1e-7d0b-4a53-9a51-3a1d2c9b7e10",
  symbol: "SOLUSDT",
  direction: "long",
  strategy: "Nested",
  kind: "bot",
  opened_at: "2026-12-06T08:48:00Z",
  entry_price: "100.00000000",
  quantity: "0.6",
  price: { value: "115", source: "market_feed", as_of: "2026-12-06T11:59:58Z", stale: false },
  unrealized_pnl: "9.00",
  unrealized_pnl_percent: "15.00",
  unrealized_r: "1.80",
  realized_pnl: "5.00",
  stop_price: "100.5",
  stop_moved: true,
  stop_distance_percent: "12.61",
  risk_from_here: "8.70",
  targets: [
    { label: "TP1", price: "110", size_percent: "30.0", status: "filled", pnl_if_hit: null, realized_pnl: "3.00" },
    { label: "TP2", price: "120", size_percent: "20.0", status: "partial", pnl_if_hit: "2.00", realized_pnl: "2.00" },
    { label: "TP3", price: "130", size_percent: "20.0", status: "open", pnl_if_hit: "6.00", realized_pnl: null },
    { label: "Runner", price: null, size_percent: "20.0", status: "open", pnl_if_hit: null, realized_pnl: null },
  ],
  can_close: true,
};

const manual: OpenPosition = {
  ...bot,
  trade_id: "9b2f6a44-12cd-4c0e-8f3e-6f0f2b1a4d77",
  symbol: "TAO-USDT",
  direction: "short",
  strategy: "Manual",
  kind: "manual",
  entry_price: "200",
  quantity: "2",
  price: { value: "204", source: "blofin_demo_mark", as_of: "2026-12-06T11:59:30Z", stale: false },
  unrealized_pnl: "-8.00",
  unrealized_pnl_percent: "-2.00",
  unrealized_r: null,
  realized_pnl: null,
  stop_price: null,
  stop_moved: false,
  stop_distance_percent: null,
  risk_from_here: null,
  targets: [],
  can_close: false,
};

const view = (items: OpenPosition[], sample = false): DashboardOpenPositions => ({
  sample,
  generated_at: "2026-12-06T12:00:00Z",
  items,
});

const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  latest.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("OpenPositions", () => {
  it("shows one row per position with P&L in $, % and R, the stop and the take-profits", async () => {
    latest.mockResolvedValue(view([bot, manual]));
    render(<OpenPositions now={NOW} />);
    const rows = await screen.findAllByTestId("open-position");
    expect(rows).toHaveLength(2);
    const first = within(rows[0]!);
    for (const text of ["SOL", "Long", "Nested", "Open 3h 12m"]) expect(rows[0]).toHaveTextContent(text);
    expect(first.getByTestId("open-position-pnl")).toHaveTextContent("+$9.00 · +15.00% · +1.80 R");
    expect(first.getByTestId("open-position-pnl")).toHaveClass("text-success");
    expect(rows[0]).toHaveTextContent("Stop (moved)100.5");
    // The stop sits above entry on this long: hitting it gives back profit, it risks no loss.
    expect(rows[0]).toHaveTextContent("12.61% away$8.70 profit given back if stopped");
    expect(first.getByTestId("open-position-price-source")).toHaveTextContent("Price · Market feed · 2 s ago");
    expect(rows[0]).toHaveTextContent("Taken so far+$5.00");
    expect(rows[0]).toHaveTextContent("TP1 · 110 · 30% of the position · filled, +$3.00");
    expect(rows[0]).toHaveTextContent(
      "TP2 · 120 · 20% of the position · part filled, +$2.00 · +$2.00 if hit on the rest",
    );
    expect(rows[0]).toHaveTextContent("TP3 · 130 · 20% of the position · +$6.00 if hit");
    expect(rows[0]).toHaveTextContent("Runner · 20% of the position · trails the stop");
    expect(first.getByTestId("open-position-bar")).toHaveAttribute(
      "aria-label",
      "Entry 100, Stop 100.5, TP1 110, TP2 120, TP3 130, Now 115",
    );
    // A closable bot trade gets "Close now" here, and the section a "Close all".
    expect(first.getByRole("button", { name: "Close now" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Close all" })).toBeEnabled();

    const second = within(rows[1]!);
    for (const text of ["TAO", "Short", "Manual", "None recorded", "No take-profit recorded."]) {
      expect(rows[1]).toHaveTextContent(text);
    }
    expect(second.getByTestId("open-position-pnl")).toHaveTextContent("−$8.00 · −2.00%");
    expect(second.getByTestId("open-position-pnl")).toHaveClass("text-danger");
    expect(second.getByTestId("open-position-price-source")).toHaveTextContent("Price · BloFin demo · 30 s ago");
    expect(second.queryByRole("button", { name: "Close now" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("open-positions-sample")).not.toBeInTheDocument();
    expectNoIdentifiers(screen.getByTestId("open-positions"));
  });

  it("shows the empty state", async () => {
    latest.mockResolvedValue(view([]));
    render(<OpenPositions />);
    expect(await screen.findByTestId("open-positions-empty")).toHaveTextContent("No open positions");
  });

  it("shows 'Price stale' instead of a P&L when the price is stale", async () => {
    const stale: OpenPosition = {
      ...bot,
      price: { value: "115", source: "market_feed", as_of: null, stale: true },
      unrealized_pnl: null,
      unrealized_pnl_percent: null,
      unrealized_r: null,
      stop_distance_percent: null,
      risk_from_here: null,
    };
    latest.mockResolvedValue(view([stale]));
    render(<OpenPositions now={NOW} />);
    const row = await screen.findByTestId("open-position");
    expect(within(row).getByTestId("open-position-stale")).toHaveTextContent("Price stale");
    expect(within(row).queryByTestId("open-position-pnl")).not.toBeInTheDocument();
    expect(row).toHaveTextContent("Current price—");
    expect(row).not.toHaveTextContent("at risk from here");
    expect(within(row).getByTestId("open-position-bar").getAttribute("aria-label")).not.toContain("Now");
    expect(row).toHaveTextContent("TP3 · 130 · 20% of the position · +$6.00 if hit");
  });

  it("says 'at risk' for a stop on the loss side and flags a price already through the stop", async () => {
    const atRisk = { ...bot, stop_price: "95", stop_moved: false, stop_distance_percent: "17.39", risk_from_here: "12.00" };
    const through = { ...manual, stop_price: "203", stop_distance_percent: "-0.49", risk_from_here: "-2.00" };
    latest.mockResolvedValue(view([atRisk, through]));
    render(<OpenPositions now={NOW} />);
    const rows = await screen.findAllByTestId("open-position");
    expect(rows[0]).toHaveTextContent("17.39% away$12.00 at risk from here");
    expect(within(rows[1]!).getByTestId("open-position-through-stop")).toHaveTextContent("Price is through the stop");
    expect(rows[1]).not.toHaveTextContent("away");
    expect(rows[1]).not.toHaveTextContent("at risk from here");
  });

  it("labels a guest demo's positions as sample data", async () => {
    const sample = { ...bot, can_close: false, price: { ...bot.price, source: "sample" as const } };
    latest.mockResolvedValue(view([sample], true));
    render(<OpenPositions now={NOW} />);
    expect(await screen.findByTestId("open-positions-sample")).toHaveTextContent(
      "Sample data · not a real account",
    );
    expect(screen.getByTestId("open-positions")).toHaveTextContent("Sample positions and prices for the demo.");
    expect(screen.queryByRole("button", { name: "Close now" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close all" })).not.toBeInTheDocument();
  });

  it("closes one trade after a confirmation, through the Bot page's close request", async () => {
    latest.mockResolvedValue(view([bot]));
    vi.mocked(api.autonomous.demoTrades).mockResolvedValue({
      enabled: true,
      items: [
        {
          command_id: "cmd-1",
          journal_trade_id: bot.trade_id,
          symbol: "SOLUSDT",
          direction: "long",
          close_status: "none",
        },
      ],
    } as never);
    vi.mocked(api.autonomous.closeDemoTrade).mockResolvedValue({} as never);
    render(<OpenPositions now={NOW} />);
    (await screen.findByRole("button", { name: "Close now" })).click();
    const dialog = await screen.findByTestId("dashboard-close-confirm");
    expect(dialog).toHaveTextContent("Close SOL long now?");
    within(dialog).getByRole("button", { name: "Close now" }).click();
    await waitFor(() => expect(api.autonomous.closeDemoTrade).toHaveBeenCalledWith("cmd-1"));
    expect(await screen.findByRole("button", { name: "Closing…" })).toBeDisabled();
  });

  it("closes all bot trades after a confirmation", async () => {
    latest.mockResolvedValue(view([bot]));
    vi.mocked(api.autonomous.closeAllDemoTrades).mockResolvedValue([] as never);
    render(<OpenPositions now={NOW} />);
    (await screen.findByRole("button", { name: "Close all" })).click();
    const dialog = await screen.findByTestId("dashboard-close-confirm");
    expect(dialog).toHaveTextContent("Close all bot trades now?");
    within(dialog).getByRole("button", { name: "Close all" }).click();
    await waitFor(() => expect(api.autonomous.closeAllDemoTrades).toHaveBeenCalledTimes(1));
  });

  it("refreshes every 15 seconds while visible and pauses while hidden", async () => {
    vi.useFakeTimers();
    latest.mockResolvedValue(view([bot]));
    render(<OpenPositions now={NOW} />);
    await tick(0);
    expect(latest).toHaveBeenCalledTimes(1);
    await tick(OPEN_POSITIONS_REFRESH_MS);
    expect(latest).toHaveBeenCalledTimes(2);
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(OPEN_POSITIONS_REFRESH_MS * 3);
    expect(latest).toHaveBeenCalledTimes(2);
    visibility.mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(0);
    expect(latest).toHaveBeenCalledTimes(3);
    visibility.mockRestore();
  });

  it("withholds price figures when a refresh fails", async () => {
    vi.useFakeTimers();
    latest.mockResolvedValueOnce(view([bot])).mockRejectedValue(new Error("offline"));
    render(<OpenPositions now={NOW} />);
    await tick(0);
    expect(screen.getByTestId("open-position-pnl")).toBeInTheDocument();
    await tick(OPEN_POSITIONS_REFRESH_MS);
    expect(screen.getByTestId("open-position-stale")).toBeInTheDocument();
    expect(screen.getByTestId("open-positions")).toHaveTextContent("Couldn't refresh. Prices are on hold.");
    // Backs off: the next tries come after 30 s, then 60 s (the cap), not every 15 s.
    expect(latest).toHaveBeenCalledTimes(2);
    await tick(OPEN_POSITIONS_REFRESH_MS);
    expect(latest).toHaveBeenCalledTimes(2);
    await tick(OPEN_POSITIONS_REFRESH_MS);
    expect(latest).toHaveBeenCalledTimes(3);
    await tick(OPEN_POSITIONS_MAX_BACKOFF_MS - 1000);
    expect(latest).toHaveBeenCalledTimes(3);
    latest.mockResolvedValue(view([bot]));
    await tick(1000);
    expect(latest).toHaveBeenCalledTimes(4);
    expect(screen.getByTestId("open-position-pnl")).toBeInTheDocument();
    // A success returns to the normal cadence.
    await tick(OPEN_POSITIONS_REFRESH_MS);
    expect(latest).toHaveBeenCalledTimes(5);
  });

  it("hides itself from a member who is not the owner", async () => {
    latest.mockRejectedValue(new ApiError("Forbidden", 403, null));
    const { container } = render(<OpenPositions />);
    await waitFor(() => expect(latest).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(latest).toHaveBeenCalledTimes(1);
  });

  it("formats dollars and time open", () => {
    expect(formatDollars("1234.5")).toBe("+$1,234.50");
    expect(formatDollars("-0.4")).toBe("−$0.40");
    expect(formatDollars(null)).toBe("—");
    expect(formatTimeOpen("2026-12-06T11:15:00Z", NOW)).toBe("45m");
    expect(formatTimeOpen("2026-12-04T08:00:00Z", NOW)).toBe("2d 4h");
    expect(formatTimeOpen(null, NOW)).toBeNull();
    expect(priceSourceText({ value: "1", source: "sample", as_of: null, stale: false }, NOW)).toBe("Price · Sample price");
    expect(priceSourceText({ value: "1", source: "blofin_demo_mark", as_of: "2026-12-06T11:50:00Z", stale: true }, NOW)).toBe(
      "Price · BloFin demo · 10 min ago",
    );
    expect(priceSourceText({ value: null, source: null, as_of: null, stale: true }, NOW)).toBeNull();
  });
});
