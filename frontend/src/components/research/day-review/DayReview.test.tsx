import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  type DayReview as DayReviewData,
  type DayReviewSetup,
  researchDayReviewApi,
} from "@/lib/api/research-day-review";

import { DayReview } from "./DayReview";

// Lightweight Charts draws on canvas; jsdom has none. The fake records what the page asks for.
const chartCalls = vi.hoisted(() => ({ created: 0, removed: 0, markers: [] as unknown[][], lines: [] as unknown[] }));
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
    createChart: vi.fn(() => {
      chartCalls.created += 1;
      return {
        addSeries: () => series,
        applyOptions: vi.fn(),
        subscribeClick: vi.fn(),
        timeScale: () => ({
          fitContent: vi.fn(),
          getVisibleRange: vi.fn(() => null),
          setVisibleRange: vi.fn(),
          subscribeVisibleLogicalRangeChange: vi.fn(),
        }),
        remove: () => {
          chartCalls.removed += 1;
        },
      };
    }),
    createSeriesMarkers: vi.fn(() => ({ setMarkers: (m: unknown[]) => chartCalls.markers.push(m) })),
  };
});

function setup(over: Partial<DayReviewSetup>): DayReviewSetup {
  return {
    key: "k".repeat(32),
    symbol: "BTCUSDT",
    timeframe: "30m",
    direction: "long",
    family: "nested",
    stage: "N2",
    observed_at: "2026-11-30T10:00:00Z",
    state: "BLOCKED_BY_RISK",
    outcome: "turned_down",
    reached_final_check: true,
    skip_reason: "nested_against_4h_trend",
    gate: "trend_4h",
    duplicates: 2,
    plan: { confirmed_at: "2026-11-30T10:00:00Z", entry: "100", stop: "98", targets: ["104"] },
    markers: [
      { kind: "pattern_start", time: "2026-11-30T07:00:00Z", price: null },
      { kind: "confirmation", time: "2026-11-30T09:30:00Z", price: null },
    ],
    real: null,
    sim: {
      status: "closed",
      reason: null,
      entry: "100",
      entry_time: "2026-11-30T10:00:00Z",
      stop: "98",
      targets: [
        { label: "TP1", price: "101.5", fraction: "0.15" },
        { label: "TP2", price: "104", fraction: "0.7" },
      ],
      runner_fraction: "0.15",
      ladder_rule: "first_level",
      r: 1.25,
      exit_time: "2026-11-30T14:00:00Z",
      last_price: "103",
      events: [
        { kind: "entry", time: "2026-11-30T10:00:00Z", price: "100", fraction: "1" },
        { kind: "tp1", time: "2026-11-30T10:30:00Z", price: "101.5", fraction: "0.15" },
        { kind: "trail", time: "2026-11-30T12:00:00Z", price: "102", fraction: "0" },
        { kind: "stop", time: "2026-11-30T14:00:00Z", price: "102", fraction: "0.85" },
      ],
    },
    feedback: null,
    ...over,
  };
}

const SETUPS: DayReviewSetup[] = [
  setup({ key: "a".repeat(32) }),
  setup({
    key: "b".repeat(32),
    symbol: "ETHUSDT",
    outcome: "traded",
    skip_reason: null,
    gate: null,
    real: { status: "closed", r: 0.8 },
    sim: { ...setup({}).sim!, r: 0.9 },
  }),
  setup({
    key: "c".repeat(32),
    symbol: "ETHUSDT",
    family: "sfp",
    outcome: "never_confirmed",
    reached_final_check: false,
    skip_reason: null,
    gate: null,
    plan: null,
    sim: null,
  }),
];

function review(over: Partial<DayReviewData> = {}): DayReviewData {
  return {
    available: true,
    sample: false,
    day: "2026-11-30",
    computed_at: "2026-12-01T01:00:00Z",
    final: true,
    sim_version: "day-review-sim/v1",
    candle_source: "binance_usdm_public",
    ladder: { ladder_families: ["nested"], tp1_r: "0.75", nested_targets: "first_level", breakeven: false, runner_lookback_bars: 5 },
    summary: null,
    setups: SETUPS,
    what_if: [
      { gate: "stage_1", label: "Stage 1 allowed", refused: 0, simulated: 0, wins: 0, losses: 0, open: 0, total_r: 0, setup_keys: [] },
      { gate: "trend_4h", label: "4h-trend filter", refused: 1, simulated: 1, wins: 1, losses: 0, open: 0, total_r: 1.25, setup_keys: ["a".repeat(32)] },
    ],
    ...over,
  };
}

const CANDLES = {
  symbol: "BTCUSDT",
  timeframe: "15m" as const,
  source: "binance_usdm_public",
  sample: false,
  candles: [{ time: 1795996800, open: 100, high: 101, low: 99, close: 100.5 }],
};

let get: ReturnType<typeof vi.spyOn>;
let candles: ReturnType<typeof vi.spyOn>;
let save: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  chartCalls.created = 0;
  chartCalls.removed = 0;
  chartCalls.markers = [];
  chartCalls.lines = [];
  get = vi.spyOn(researchDayReviewApi, "get").mockResolvedValue(review());
  candles = vi.spyOn(researchDayReviewApi, "candles").mockResolvedValue(CANDLES);
  save = vi.spyOn(researchDayReviewApi, "saveFeedback").mockResolvedValue({
    verdict: "bot_wrong",
    note: "flat trend",
    updated_at: "2026-12-01T02:00:00Z",
  });
});

afterEach(() => vi.restoreAllMocks());

describe("DayReview", () => {
  it("loads the day, shows the summary line and one chart per coin", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    expect(screen.getByTestId("loading-state")).toBeInTheDocument();
    const summary = await screen.findByTestId("day-review-summary");
    expect(get).toHaveBeenCalledWith("2026-11-30");
    expect(summary).toHaveTextContent(
      "3 setups · 2 reached the final check · 1 traded · taking all eligible would have made +2.15 R",
    );
    expect(screen.getByTestId("coin-day-BTCUSDT")).toBeInTheDocument();
    expect(screen.getByTestId("coin-day-ETHUSDT")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByTestId("candle-chart")).toHaveLength(2));
    expect(screen.getAllByTestId("candle-chart")[1]).toHaveAttribute("data-markers", "2");
    // The chart containers commit before CandleChart's mount effect calls createChart, and
    // waitFor can resolve in between under load: wait for the charts themselves (flake fix).
    await waitFor(() => expect(chartCalls.created).toBe(2));
    await waitFor(() => expect(chartCalls.markers.some((m) => m.length === 2)).toBe(true));
    expect(candles).toHaveBeenCalledWith("BTCUSDT", "15m", "2026-11-29T00:00:00.000Z", "2026-12-02T00:00:00.000Z");
    expect(screen.getAllByText("Charts by TradingView")[0].closest("a")).toHaveAttribute("href", "https://www.tradingview.com/");
    expect(screen.getByText(/Fees and funding are ignored/)).toBeInTheDocument();
    expect(screen.getByText(/TP1 0.75R/)).toBeInTheDocument();
  });

  it("filters by coin, strategy and outcome and updates the summary", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    await screen.findByTestId("day-review-summary");
    fireEvent.change(screen.getByLabelText("Coin"), { target: { value: "ETHUSDT" } });
    expect(screen.queryByTestId("coin-day-BTCUSDT")).not.toBeInTheDocument();
    expect(screen.getByTestId("day-review-summary")).toHaveTextContent("2 setups · 1 reached the final check · 1 traded");
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "sfp" } });
    expect(screen.getByTestId("day-review-summary")).toHaveTextContent("1 setup · 0 reached the final check");
    fireEvent.change(screen.getByLabelText("Outcome"), { target: { value: "traded" } });
    expect(screen.getByText("No setups match these filters")).toBeInTheDocument();
  });

  it("switches the chart timeframe", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    const card = await screen.findByTestId("coin-day-BTCUSDT");
    fireEvent.click(within(card).getByRole("radio", { name: "4h" }));
    await waitFor(() =>
      expect(candles).toHaveBeenCalledWith("BTCUSDT", "4h", "2026-10-31T00:00:00.000Z", "2026-12-06T00:00:00.000Z"),
    );
  });

  it("opens a setup with price lines, the result, the skip reason and the verdict buttons", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    const card = await screen.findByTestId("coin-day-BTCUSDT");
    fireEvent.click(within(card).getByRole("button", { name: /Nested N2 long 30m/ }));
    const panel = await screen.findByTestId("setup-panel");
    await waitFor(() => expect(within(panel).getByTestId("candle-chart")).toBeInTheDocument());
    const chart = within(panel).getByTestId("candle-chart");
    expect(chart).toHaveAttribute("data-price-lines", "Entry|Stop|TP1|TP2");
    // pattern start + confirmation + entry + TP1 + exit (the trail move is not a marker)
    expect(chart).toHaveAttribute("data-markers", "5");
    await waitFor(() =>
      expect(chartCalls.lines.map((l) => (l as { title: string }).title)).toEqual(
        expect.arrayContaining(["Entry", "Stop", "TP1", "TP2"]),
      ),
    );
    expect(candles).toHaveBeenCalledWith("BTCUSDT", "30m", expect.any(String), expect.any(String));
    expect(within(panel).getByTestId("setup-result")).toHaveTextContent("+1.25 R (simulated)");
    expect(within(panel).getByTestId("skip-reason")).toHaveTextContent("Against the 4h trend");
    // "Turn into an idea" opens the Ideas form prefilled with this setup.
    const idea = new URL(within(panel).getByRole("link", { name: "Turn into an idea" }).getAttribute("href")!, "http://x");
    expect(Object.fromEntries(idea.searchParams)).toMatchObject({
      tab: "ideas",
      new: "1",
      symbol: "BTCUSDT",
      timeframe: "30m",
      family: "nested",
      day: "2026-11-30",
      setup: "a".repeat(32),
    });
    expect(idea.searchParams.get("note")).toMatch(/Nested N2 long 30m, turned down: Against the 4h trend/);

    fireEvent.change(within(panel).getByLabelText(/Short note/), { target: { value: "flat trend" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Bot was wrong" }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith("a".repeat(32), { day: "2026-11-30", verdict: "bot_wrong", note: "flat trend" }),
    );
    expect(await within(panel).findByText("Saved.")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Bot was wrong" })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the real result for a traded setup", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    const card = await screen.findByTestId("coin-day-ETHUSDT");
    fireEvent.click(within(card).getAllByRole("button", { name: /long 30m/ })[0]);
    const panel = await screen.findByTestId("setup-panel");
    expect(within(panel).getByTestId("setup-result")).toHaveTextContent("+0.80 R (real, after fees)");
    expect(within(panel).queryByTestId("skip-reason")).not.toBeInTheDocument();
  });

  it("opens a refused setup from the what-if table", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    const table = await screen.findByTestId("what-if-table");
    expect(within(table).getByText("4h-trend filter")).toBeInTheDocument();
    expect(within(table).getByText("+1.25 R")).toBeInTheDocument();
    fireEvent.click(within(table).getByRole("button", { name: "BTC 10:00" }));
    expect(await screen.findByTestId("setup-panel")).toBeInTheDocument();
  });

  it("is read-only on the demo sample day", async () => {
    get.mockResolvedValue(review({ sample: true }));
    render(<DayReview initialDay="2026-11-30" />);
    expect(await screen.findByText("Sample day with made-up data")).toBeInTheDocument();
    fireEvent.click(within(screen.getByTestId("coin-day-BTCUSDT")).getByRole("button", { name: /Nested N2/ }));
    const panel = await screen.findByTestId("setup-panel");
    expect(within(panel).getByRole("button", { name: "Good call" })).toBeDisabled();
    expect(within(panel).getByText("Verdicts are off in the demo.")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Turn into an idea" })).toBeDisabled();
  });

  it("shows the empty state when the day has not been reviewed", async () => {
    get.mockResolvedValue(review({ available: false, setups: [], what_if: [], ladder: null }));
    render(<DayReview initialDay="2026-11-29" />);
    expect(await screen.findByText("This day has not been reviewed yet")).toBeInTheDocument();
    expect(screen.queryByTestId("day-review-summary")).not.toBeInTheDocument();
  });

  it("shows the error state and retries", async () => {
    get.mockRejectedValueOnce(new Error("boom"));
    render(<DayReview initialDay="2026-11-30" />);
    const retry = await screen.findByRole("button", { name: /retry|try again/i });
    fireEvent.click(retry);
    expect(await screen.findByTestId("day-review-summary")).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("clears a saved verdict through the DELETE route", async () => {
    const saved = SETUPS.map((s, i) =>
      i === 0 ? { ...s, feedback: { verdict: "good_call" as const, note: "clean setup", updated_at: "2026-12-01T02:00:00Z" } } : s,
    );
    get.mockResolvedValue(review({ setups: saved }));
    const clear = vi.spyOn(researchDayReviewApi, "clearFeedback").mockResolvedValue(undefined);
    render(<DayReview initialDay="2026-11-30" />);
    fireEvent.click(within(await screen.findByTestId("coin-day-BTCUSDT")).getByRole("button", { name: /Nested N2/ }));
    const panel = await screen.findByTestId("setup-panel");
    expect(within(panel).getByRole("button", { name: "Good call" })).toHaveAttribute("aria-pressed", "true");
    expect(within(panel).getByLabelText(/Short note/)).toHaveValue("clean setup");
    fireEvent.click(within(panel).getByRole("button", { name: "Clear verdict" }));
    await waitFor(() => expect(clear).toHaveBeenCalledWith("a".repeat(32)));
    expect(await within(panel).findByText("Verdict cleared.")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Good call" })).toHaveAttribute("aria-pressed", "false");
    expect(within(panel).getByLabelText(/Short note/)).toHaveValue("");
    expect(within(panel).queryByRole("button", { name: "Clear verdict" })).not.toBeInTheDocument();
  });

  it("offers no Clear verdict without a verdict or on the demo", async () => {
    get.mockResolvedValue(review({ sample: true, setups: SETUPS.map((s) => ({ ...s, feedback: { verdict: "bot_wrong" as const, note: null, updated_at: "2026-12-01T02:00:00Z" } })) }));
    render(<DayReview initialDay="2026-11-30" />);
    fireEvent.click(within(await screen.findByTestId("coin-day-BTCUSDT")).getByRole("button", { name: /Nested N2/ }));
    const panel = await screen.findByTestId("setup-panel");
    expect(within(panel).queryByRole("button", { name: "Clear verdict" })).not.toBeInTheDocument();
  });

  it("says when a day was truncated to its first setups", async () => {
    const summary = {
      setups: 3,
      reached_final_check: 2,
      traded: 1,
      turned_down: 1,
      never_confirmed: 1,
      all_eligible_simulated: 2,
      all_eligible_r: 2.15,
      all_eligible_open: 0,
      coins: ["BTCUSDT", "ETHUSDT"],
    };
    get.mockResolvedValueOnce(review({ summary: { ...summary, truncated: true, setup_row_limit: 4000 } }));
    const { unmount } = render(<DayReview initialDay="2026-11-30" />);
    expect(await screen.findByTestId("day-review-truncated")).toHaveTextContent(
      "Showing the first 3 setups of this day. The bot recorded more than 4,000 setup records",
    );
    unmount();
    get.mockResolvedValueOnce(review({ summary }));
    render(<DayReview initialDay="2026-11-30" />);
    await screen.findByTestId("day-review-summary");
    expect(screen.queryByTestId("day-review-truncated")).not.toBeInTheDocument();
  });

  it("loads another day from the picker", async () => {
    render(<DayReview initialDay="2026-11-30" />);
    await screen.findByTestId("day-review-summary");
    fireEvent.change(screen.getByLabelText("Day (UTC)"), { target: { value: "2026-11-28" } });
    await waitFor(() => expect(get).toHaveBeenCalledWith("2026-11-28"));
  });
});
