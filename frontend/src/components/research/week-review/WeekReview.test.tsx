import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { researchDayReviewApi } from "@/lib/api/research-day-review";
import { researchWeekReviewApi, type WeekReview, type WeekTrade } from "@/lib/api/research-week-review";
import { currentWeekStart, shiftWeek } from "@/lib/research-week-review";

import { WeekReview as WeekReviewTab } from "./WeekReview";

const chartCalls = vi.hoisted(() => ({ lines: [] as unknown[], markers: [] as unknown[][] }));
vi.mock("lightweight-charts", () => {
  const series = {
    setData: vi.fn(),
    applyOptions: vi.fn(),
    createPriceLine: vi.fn((options: unknown) => {
      chartCalls.lines.push(options);
      return options;
    }),
    removePriceLine: vi.fn(),
  };
  return {
    CandlestickSeries: {},
    LineStyle: { Solid: 0, Dashed: 2 },
    createChart: vi.fn(() => ({
      addSeries: () => series,
      applyOptions: vi.fn(),
      subscribeClick: vi.fn(),
      timeScale: () => ({
        fitContent: vi.fn(),
        getVisibleRange: vi.fn(() => null),
        setVisibleRange: vi.fn(),
        subscribeVisibleLogicalRangeChange: vi.fn(),
      }),
      remove: vi.fn(),
    })),
    createSeriesMarkers: vi.fn(() => ({ setMarkers: (m: unknown[]) => chartCalls.markers.push(m) })),
  };
});

let guest = false;
vi.mock("@/hooks/useGuestSandbox", () => ({ useGuestSandbox: () => ({ isGuest: guest }) }));

function trade(over: Partial<WeekTrade> = {}): WeekTrade {
  return {
    key: "t1",
    kind: "bot",
    symbol: "BTCUSDT",
    direction: "long",
    strategy: "Nested",
    timeframe: "30m",
    status: "closed",
    entry_time: "2026-12-08T10:00:00Z",
    entry_price: "100",
    stop: "98",
    targets: [{ label: "TP1", price: "103" }, { label: "TP2", price: "106" }],
    exit_time: "2026-12-08T10:12:00Z",
    exit_price: "98",
    exit_reason: "stop_loss",
    r: -1,
    net_pnl: "-10",
    fills: [],
    what_if: {
      status: "ok",
      reason: null,
      mfe_r: 0.21,
      mae_r: -1.1,
      targets: [{ label: "TP1", price: "103", r: 1.5, reached: "after_exit", reached_at: "2026-12-08T10:50:00Z" }],
      after_exit: { candles: 48, complete: true, best_r: 1.8, worst_r: -1.5 },
      wider_stop: { status: "found", stop_r: 1.51, stop_price: "96.98", tp1_r_at_wider_stop: 0.99, tp1_r_at_planned_stop: 1.5 },
      ran_further_r: null,
    },
    ...over,
  };
}

const TRADES = [
  trade(),
  trade({ key: "t2", symbol: "ETHUSDT", strategy: "SFP", r: 3, net_pnl: "30", exit_price: "208", exit_reason: "take_profit", what_if: { ...trade().what_if!, wider_stop: null, ran_further_r: 2 } }),
];

function review(over: Partial<WeekReview> = {}): WeekReview {
  return {
    available: true,
    sample: false,
    week_start: currentWeekStart(),
    week_end: shiftWeek(currentWeekStart(), 1),
    include_hand: false,
    computed_at: "2026-12-13T12:00:00Z",
    candle_source: "binance_usdm_public",
    after_exit_candles: 48,
    sim_version: "week-review/v1",
    trades: TRADES,
    summary: {
      trades: 2, wins: 1, losses: 1, open: 0, total_r: 2, net_pnl: "20.00", analysed: 2, avg_mfe_r: 1.5, avg_mae_r: -0.8,
      losers_analysed: 1, losers_never_in_profit: 0, losers_in_profit_then_reversed: 1,
      by_strategy: [
        { name: "Nested", trades: 1, wins: 0, losses: 1, open: 0, total_r: -1, net_pnl: "-10.00" },
        { name: "SFP", trades: 1, wins: 1, losses: 0, open: 0, total_r: 3, net_pnl: "30.00" },
      ],
      by_coin: [
        { name: "BTCUSDT", trades: 1, wins: 0, losses: 1, open: 0, total_r: -1, net_pnl: "-10.00" },
        { name: "ETHUSDT", trades: 1, wins: 1, losses: 0, open: 0, total_r: 3, net_pnl: "30.00" },
      ],
    },
    candle_limit_skipped: 0,
    truncated: false,
    note: { text: "", updated_at: null },
    ...over,
  };
}

const CANDLES = { symbol: "BTCUSDT", timeframe: "30m" as const, source: "x", sample: false, candles: [{ time: 1796000000, open: 100, high: 101, low: 99, close: 100.5 }] };

let get: ReturnType<typeof vi.spyOn>;
let candles: ReturnType<typeof vi.spyOn>;
let saveNote: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  guest = false;
  chartCalls.lines = [];
  chartCalls.markers = [];
  get = vi.spyOn(researchWeekReviewApi, "get").mockResolvedValue(review());
  candles = vi.spyOn(researchDayReviewApi, "candles").mockResolvedValue(CANDLES);
  saveNote = vi.spyOn(researchWeekReviewApi, "saveNote").mockResolvedValue({ text: "Stops too tight", updated_at: "2026-12-13T13:00:00Z" });
});
afterEach(() => vi.restoreAllMocks());

describe("WeekReview", () => {
  it("lists the week's trades as cards and a table, with the summary and the plain-words rules", async () => {
    render(<WeekReviewTab />);
    expect(await screen.findByTestId("week-summary-line")).toHaveTextContent("2 trades · 1 won · 1 lost · +2.00 R");
    expect(get).toHaveBeenCalledWith(currentWeekStart(), false);
    expect(screen.getAllByTestId("trade-card")).toHaveLength(2);
    const table = within(screen.getByTestId("trade-list")).getByTestId("data-table");
    for (const header of ["Coin", "Strategy", "Entry time (UTC)", "Stop", "TP1", "TP2", "TP3", "Exit", "Result", "Net P&L"]) {
      expect(within(table).getByText(header)).toBeInTheDocument();
    }
    expect(within(table).getByText("−1.00 R")).toBeInTheDocument();
    expect(screen.getByTestId("loser-split")).toHaveTextContent("1 were in profit, then reversed");
    expect(screen.getByText(/Fees and funding are not included/)).toBeInTheDocument();
    expect(screen.getByText(/next 48 candles of the trade's own timeframe/)).toBeInTheDocument();
    expect(screen.getAllByText("Charts by TradingView").length).toBeGreaterThan(0);
    // No id or raw code on the page.
    expect(document.body.textContent).not.toMatch(/\bt1\b|stop_loss|take_profit|paper_execution/);
  });

  it("opens the trade chart with entry, stop and take-profit lines, the timeframe buttons and the what-if lines", async () => {
    render(<WeekReviewTab />);
    fireEvent.click((await screen.findAllByTestId("trade-card"))[0]);
    const panel = await screen.findByTestId("trade-panel");
    await waitFor(() => expect(candles).toHaveBeenCalled());
    // The trade's own timeframe is the default; the window holds the whole trade plus context.
    const [symbol, tf, start, end] = candles.mock.calls[0];
    expect([symbol, tf]).toEqual(["BTCUSDT", "30m"]);
    expect(Date.parse(start)).toBeLessThan(Date.parse("2026-12-08T10:00:00Z"));
    expect(Date.parse(end)).toBeGreaterThan(Date.parse("2026-12-08T10:12:00Z"));
    const chart = await within(panel).findByTestId("candle-chart");
    expect(chart).toHaveAttribute("data-price-lines", "Entry|Stop|TP1|TP2");
    expect(within(panel).getByRole("radiogroup", { name: "Trade chart timeframe" }) ?? true).toBeTruthy();
    expect(within(panel).getByTestId("chart-range")).toHaveTextContent("30m candles");
    const whatIf = within(panel).getByTestId("what-if");
    expect(whatIf).toHaveTextContent("Worst move against it");
    expect(whatIf).toHaveTextContent("would have survived until price reached TP1");
    const control = within(panel).getByRole("radiogroup", { name: "Trade chart timeframe" });
    expect(within(control).getAllByRole("radio").map((b) => b.textContent)).toEqual(["5m", "15m", "30m", "1h", "4h", "1D"]);
    // Another timeframe re-reads the candles, and the entry, stop and take-profit lines stay.
    for (const tf of ["1h", "5m", "1d"]) {
      fireEvent.click(within(control).getByRole("radio", { name: tf === "1d" ? "1D" : tf }));
      await waitFor(() => expect(candles.mock.calls.some((c: unknown[]) => c[1] === tf)).toBe(true));
      expect(await within(panel).findByTestId("candle-chart")).toHaveAttribute("data-price-lines", "Entry|Stop|TP1|TP2");
    }
    // Every read stays inside the route's 500-candle cap.
    for (const [, tf, start, end] of candles.mock.calls as [string, string, string, string][]) {
      const step = { "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400 }[tf]!;
      expect((Date.parse(end) - Date.parse(start)) / 1000 / step).toBeLessThanOrEqual(500);
    }
    // The entry and exit markers are on the candle of the chosen timeframe.
    await waitFor(() => expect(chartCalls.markers.at(-1)).toHaveLength(2));
    const day = chartCalls.markers.at(-1) as { time: number }[];
    expect(day[0].time).toBe(Date.parse("2026-12-08T00:00:00Z") / 1000);
  });

  it("moves between weeks and toggles hand-placed trades", async () => {
    render(<WeekReviewTab />);
    await screen.findByTestId("week-summary-line");
    expect(screen.getByRole("button", { name: "Next week" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous week" }));
    await waitFor(() => expect(get).toHaveBeenLastCalledWith(shiftWeek(currentWeekStart(), -1), false));
    expect(screen.getByRole("button", { name: "Next week" })).toBeEnabled();
    fireEvent.click(screen.getByLabelText("Include hand-placed demo trades"));
    await waitFor(() => expect(get).toHaveBeenLastCalledWith(shiftWeek(currentWeekStart(), -1), true));
  });

  it("saves the conclusions and only then offers Turn into an idea with the text", async () => {
    get.mockResolvedValue(review({ note: { text: "", updated_at: null } }));
    render(<WeekReviewTab />);
    const box = await screen.findByLabelText("Conclusions for this week");
    expect(screen.queryByTestId("turn-into-idea")).not.toBeInTheDocument();
    fireEvent.change(box, { target: { value: "Stops too tight" } });
    fireEvent.click(screen.getByRole("button", { name: "Save conclusions" }));
    await waitFor(() => expect(saveNote).toHaveBeenCalledWith(currentWeekStart(), "Stops too tight"));
    const link = await screen.findByTestId("turn-into-idea");
    const params = new URL(link.getAttribute("href")!, "https://app.test").searchParams;
    expect(params.get("tab")).toBe("ideas");
    expect(params.get("text")).toContain("Stops too tight");
  });

  it("shows a saved note, an empty week and a failed load with a retry", async () => {
    get.mockResolvedValue(review({ trades: [], summary: { ...review().summary!, trades: 0 }, note: { text: "Kept note", updated_at: "2026-12-12T09:00:00Z" } }));
    render(<WeekReviewTab />);
    expect(await screen.findByText("No trades this week")).toBeInTheDocument();
    expect(screen.getByLabelText("Conclusions for this week")).toHaveValue("Kept note");
    get.mockRejectedValueOnce(new Error("boom"));
    fireEvent.click(screen.getByRole("button", { name: "Previous week" }));
    expect(await screen.findByRole("button", { name: /retry|try again/i })).toBeInTheDocument();
  });

  it("is read-only in the demo and labels the sample", async () => {
    guest = true;
    get.mockResolvedValue(review({ sample: true, week_start: "2026-11-16", week_end: "2026-11-23", note: { text: "Sample conclusion", updated_at: "2026-12-04T00:00:00Z" } }));
    render(<WeekReviewTab />);
    expect(await screen.findByText("Sample week with made-up data")).toBeInTheDocument();
    expect(screen.getByTestId("week-label")).toHaveTextContent("16 Nov – 22 Nov 2026");
    expect(screen.getByLabelText("Conclusions for this week")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save conclusions" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Turn into an idea" })).toBeDisabled();
  });
});
