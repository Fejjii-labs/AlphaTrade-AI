import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ResearchLab, runHref } from "@/components/research/ResearchLab";
import { type DayReviewCandles, researchDayReviewApi } from "@/lib/api/research-day-review";
import { RESEARCH_LAB, type ResearchLabData, type ResearchRun } from "@/lib/research-lab";
import { type RunDetailFile, type RunTrade, SAMPLE_RUN_URL } from "@/lib/research-lab/run-detail";

import { HOLDOUT_DETAIL_NOTE, NEW_RUNS_NOTE, NO_DETAIL_NOTE } from "./RunDetail";
import { GUEST_CHART_NOTE, SAMPLE_CHART_NOTE } from "./TradeCompare";

// Lightweight Charts draws on canvas; jsdom has none.
vi.mock("lightweight-charts", () => {
  const series = { setData: vi.fn(), applyOptions: vi.fn(), createPriceLine: vi.fn((o: unknown) => o), removePriceLine: vi.fn() };
  return {
    CandlestickSeries: {},
    LineStyle: { Solid: 0, Dashed: 2 },
    createChart: vi.fn(() => ({
      addSeries: () => series,
      applyOptions: vi.fn(),
      subscribeClick: vi.fn(),
      timeScale: () => ({ fitContent: vi.fn(), getVisibleRange: vi.fn(() => null), setVisibleRange: vi.fn(), subscribeVisibleLogicalRangeChange: vi.fn() }),
      remove: vi.fn(),
    })),
    createSeriesMarkers: vi.fn(() => ({ setMarkers: vi.fn() })),
  };
});

const guest = vi.hoisted(() => ({ isGuest: false }));
vi.mock("@/hooks/useGuestSandbox", () => ({ useGuestSandbox: () => ({ isGuest: guest.isGuest, expiresAt: null }) }));

const ENTRY = 1_717_236_000; // 2024-06-01 10:00 UTC
const FILE = "05caadabdea9_dev.json";

function trade(id: string, over: Partial<RunTrade> = {}): RunTrade {
  return {
    id,
    symbol: "BTCUSDT",
    tf: "15m",
    family: "nested",
    direction: "long",
    period: "2023-11..2024-10",
    entryTime: ENTRY,
    entry: 100,
    stop: 98,
    delta: 1.5,
    base: { taken: true, r: -1.05, targets: [[101.5, 0.15], [104, 0.5]], fills: [[ENTRY + 3600, 1, 98, "stop"]], exitTime: ENTRY + 3600 },
    cand: {
      taken: true,
      r: 0.45,
      targets: [[102, 0.5]],
      fills: [
        [ENTRY + 1800, 0.5, 102, "target"],
        [ENTRY + 9000, 0.5, 100.1, "stop"],
      ],
      exitTime: ENTRY + 9000,
    },
    ...over,
  };
}

function detail(over: Partial<RunDetailFile> = {}): RunDetailFile {
  return {
    version: 1,
    fingerprint: "05caadab",
    set: "dev",
    slippageBps: 3,
    trades: 1128,
    breakdowns: {
      coin: [
        { label: "BTCUSDT", trades: 177, diff: 0.0107, diffNetR: 1.89, countChange: -64 },
        { label: "ETHUSDT", trades: 264, diff: -0.0939, diffNetR: -24.79, countChange: -105 },
      ],
      period: [{ label: "2023-11..2024-10", trades: 482, diff: 0.0148, diffNetR: 7.11, countChange: 0 }],
      timeframe: [
        { label: "15m", trades: 416, diff: 0.0775, diffNetR: 32.23, countChange: 0 },
        { label: "1h", trades: 1, diff: 0, diffNetR: 0, countChange: 0 },
      ],
    },
    lists: {
      improvedTotal: 263,
      worsenedTotal: 1,
      improved: [
        trade("a", { delta: 1.5 }),
        trade("b", { symbol: "ETHUSDT", direction: "short", delta: 0.9, entryTime: ENTRY + 86_400, base: { taken: true, r: -0.3, targets: [], fills: [], exitTime: ENTRY + 90_000 }, cand: { taken: false, r: 0, reason: "filter_trend_4h" } }),
      ],
      worsened: [trade("c", { symbol: "ZECUSDT", delta: -2.2, base: { taken: true, r: 2.2, targets: [[110, 1]], fills: [[ENTRY + 600, 1, 110, "target"]], exitTime: ENTRY + 600 }, cand: { taken: false, r: 0, reason: "filter_trend_4h" } })],
    },
    ...over,
  };
}

function run(over: Partial<ResearchRun> = {}): ResearchRun {
  return {
    key: "1:filter-trend-4h:dev",
    timestamp: "2026-12-03T01:02:40Z",
    title: "Filter trend 4h",
    hypothesis: null,
    set: "dev",
    slippageBps: 3,
    trades: 1128,
    tradesTaken: 691,
    rPerTradeBase: -0.034,
    rPerTradeCandidate: -0.016,
    diff: 0.018,
    ciLow: -0.036,
    ciHigh: 0.071,
    losersFixed: 263,
    winnersBroken: 174,
    periodsBetter: 2,
    periodsTotal: 2,
    passed: false,
    fingerprint: "05caadab",
    ideaIds: [],
    detail: { file: FILE, trades: true },
    ...over,
  };
}

function lab(runs: ResearchRun[]): ResearchLabData {
  return { ...RESEARCH_LAB, updated: runs[0]?.timestamp ?? null, runs };
}

const CANDLES: DayReviewCandles = {
  symbol: "BTCUSDT",
  timeframe: "15m",
  source: "binance_usdm",
  sample: false,
  candles: [{ time: ENTRY, open: 100, high: 101, low: 99, close: 100.5 }],
};

let fetchMock: ReturnType<typeof vi.fn>;
let candles: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  guest.isGuest = false;
  fetchMock = vi.fn(async () => new Response(JSON.stringify(detail())));
  vi.stubGlobal("fetch", fetchMock);
  candles = vi.spyOn(researchDayReviewApi, "candles").mockResolvedValue(CANDLES);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function open(item: ResearchRun = run()) {
  return render(<ResearchLab data={lab([item])} focusKey={item.key} />);
}

async function openTrade(name: RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
  return screen.findByTestId("trade-compare");
}

describe("Results: lazy loading", () => {
  it("loads nothing until a run is opened and links each run to its own URL", () => {
    const item = run();
    render(<ResearchLab data={lab([item])} />);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(candles).not.toHaveBeenCalled();
    expect(screen.queryByTestId("run-detail")).not.toBeInTheDocument();
    const links = screen.getAllByTestId("research-open-run");
    expect(links[0]).toHaveAttribute("href", runHref(item));
    expect(runHref(item)).toBe("/research?tab=results&run=1%3Afilter-trend-4h%3Adev#research-run-detail");
    expect(links[0]).toHaveAccessibleName("Open Filter trend 4h: charts and trades");
  });

  it("fetches the per-run file once when a run is opened, and candles only for an opened trade", async () => {
    open();
    expect(screen.getByTestId("loading-state")).toHaveTextContent("Loading the detail of this run");
    await screen.findByTestId("run-breakdowns");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    // The run's timestamp is the cache key: a re-run never shows the older run's file.
    expect(fetchMock.mock.calls[0]![0]).toBe(`/research-lab/runs/${FILE}?v=2026-12-03T01%3A02%3A40Z`);
    expect(fetchMock.mock.calls[0]![1]).toBeUndefined(); // default HTTP caching, no force-cache
    expect(candles).not.toHaveBeenCalled();
    expect(screen.queryByTestId("trade-compare")).not.toBeInTheDocument();
  });
});

describe("Results: breakdown bars", () => {
  it("draws coin, period and timeframe bars with value, direction and trade count", async () => {
    open();
    const coin = await screen.findByTestId("run-breakdown-by-coin");
    const rows = within(coin).getAllByTestId("run-breakdown-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("BTC");
    expect(rows[0]).toHaveTextContent("+0.011R");
    expect(rows[0]).toHaveTextContent("177 trades");
    expect(within(rows[0]!).getByTestId("run-breakdown-bar")).toHaveAttribute("data-direction", "better");
    expect(rows[1]).toHaveTextContent("-0.094R");
    expect(within(rows[1]!).getByTestId("run-breakdown-bar")).toHaveAttribute("data-direction", "worse");
    expect(rows[0]).toHaveAttribute("title", expect.stringContaining("64 skipped"));
    // One scale for the three charts: the biggest change fills half the track.
    expect(within(rows[1]!).getByTestId("run-breakdown-bar")).toHaveStyle({ width: "50%" });
    expect(screen.getByTestId("run-breakdown-by-period")).toHaveTextContent("2023-11 – 2024-10");
    const timeframe = within(screen.getByTestId("run-breakdown-by-timeframe")).getAllByTestId("run-breakdown-row");
    expect(timeframe[1]).toHaveTextContent("1 trade");
    expect(within(timeframe[1]!).queryByTestId("run-breakdown-bar")).not.toBeInTheDocument(); // zero change: no bar
    expect(screen.getByTestId("run-breakdowns")).toHaveTextContent("over the 1128 trades");
  });
});

describe("Results: trade lists", () => {
  it("shows both lists with totals and sorts by a clicked column", async () => {
    open();
    const improved = await screen.findByTestId("run-trades-improved");
    expect(within(improved).getByRole("heading", { name: "Losing trades the candidate improved" })).toBeInTheDocument();
    expect(screen.getByTestId("run-trades-improved-count")).toHaveTextContent("The 2 biggest of 263");
    expect(screen.getByTestId("run-trades-worsened-count")).toHaveTextContent("1 trade.");
    const ids = () => within(improved).getAllByTestId("run-trade-row").map((row) => row.textContent);
    expect(ids()[0]).toContain("BTC long · Nested · 15m");
    expect(ids()[0]).toContain("-1.05R");
    expect(ids()[0]).toContain("+0.45R");
    expect(ids()[0]).toContain("+1.50R");
    expect(ids()[1]).toContain("ETH short");
    expect(ids()[1]).toContain("skipped");
    const change = within(improved).getByRole("columnheader", { name: /Change/ });
    expect(change).toHaveAttribute("aria-sort", "descending");
    fireEvent.click(within(change).getByRole("button"));
    expect(change).toHaveAttribute("aria-sort", "ascending");
    expect(ids()[0]).toContain("ETH short");
    const base = within(improved).getByRole("columnheader", { name: /Current rules/ });
    fireEvent.click(within(base).getByRole("button"));
    expect(base).toHaveAttribute("aria-sort", "descending");
    expect(change).toHaveAttribute("aria-sort", "none");
    expect(ids()[0]).toContain("ETH short"); // -0.30R is the higher baseline R
    expect(within(screen.getByTestId("run-trades-worsened")).getAllByTestId("run-trade-row")[0]).toHaveTextContent("-2.20R");
  });

  it("says so when a list is empty", async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify(detail({ lists: { improvedTotal: 0, worsenedTotal: 0, improved: [], worsened: [] } }))));
    open();
    expect(await screen.findByTestId("run-trades-improved-count")).toHaveTextContent("The candidate improved no losing trade.");
    expect(screen.getByTestId("run-trades-worsened-count")).toHaveTextContent("The candidate made no winning trade worse.");
    expect(screen.queryAllByTestId("run-trade-row")).toHaveLength(0);
  });
});

describe("Results: one trade, two versions", () => {
  it("opens a clicked trade with both versions, their levels, exits and R", async () => {
    open();
    const panel = await openTrade(/BTC long · Nested · 15m/);
    const base = within(panel).getByTestId("trade-version-base");
    const cand = within(panel).getByTestId("trade-version-cand");
    expect(within(base).getByRole("heading", { name: "Current rules" })).toBeInTheDocument();
    expect(within(cand).getByRole("heading", { name: "Candidate: Filter trend 4h" })).toBeInTheDocument();
    expect(within(base).getByTestId("trade-version-base-r")).toHaveTextContent("-1.05R");
    expect(within(cand).getByTestId("trade-version-cand-r")).toHaveTextContent("+0.45R");
    await waitFor(() => expect(within(panel).getAllByTestId("candle-chart")).toHaveLength(2));
    const [left, right] = within(panel).getAllByTestId("candle-chart");
    expect(left).toHaveAttribute("data-price-lines", "Entry|Stop|TP1|TP2");
    expect(left).toHaveAttribute("data-markers", "2"); // entry + the stop
    expect(right).toHaveAttribute("data-price-lines", "Entry|Stop|TP1");
    expect(right).toHaveAttribute("data-markers", "3"); // entry, TP1, stop
    expect(base).toHaveTextContent("Stop (initial)");
    expect(within(cand).getByRole("list", { name: /exits/ })).toHaveTextContent("TP1 · 50% at 102");
    expect(within(cand).getByRole("list", { name: /exits/ })).toHaveTextContent("1 Jun 2024, 10:30 UTC");
    // One candle read serves both charts: the trade's own timeframe, a bounded window.
    expect(candles).toHaveBeenCalledTimes(1);
    const [symbol, timeframe, start, end] = candles.mock.calls[0]!;
    expect([symbol, timeframe]).toEqual(["BTCUSDT", "15m"]);
    expect((Date.parse(end as string) - Date.parse(start as string)) / 900_000).toBeLessThanOrEqual(480);
    expect(Date.parse(start as string) / 1000).toBeLessThan(ENTRY);
  });

  it("puts the current rules first and the candidate second, side by side from tablet width up", async () => {
    open();
    const panel = await openTrade(/BTC long/);
    const grid = within(panel).getByTestId("trade-compare-panels");
    // Stacked by default (phone); two columns from the md breakpoint.
    expect(grid.className).toContain("grid");
    expect(grid.className).toContain("md:grid-cols-2");
    expect(grid.className).not.toMatch(/(^|\s)grid-cols-2/);
    expect(Array.from(grid.children).map((node) => node.getAttribute("data-testid"))).toEqual(["trade-version-base", "trade-version-cand"]);
  });

  it("switches both charts with the 15m / 30m / 1h / 4h buttons and closes", async () => {
    open();
    const panel = await openTrade(/BTC long/);
    const control = within(panel).getByRole("radiogroup", { name: "Trade chart timeframe" });
    expect(within(control).getAllByRole("radio").map((b) => b.textContent)).toEqual(["5m", "15m", "30m", "1h", "4h", "1D"]);
    fireEvent.click(within(control).getByRole("radio", { name: "4h" }));
    await waitFor(() => expect(candles).toHaveBeenCalledTimes(2));
    expect(candles.mock.calls[1]![1]).toBe("4h");
    fireEvent.click(within(panel).getByRole("button", { name: "Close the trade comparison" }));
    expect(screen.queryByTestId("trade-compare")).not.toBeInTheDocument();
  });

  it("explains a trade the candidate skipped and still shows the current-rules version", async () => {
    open();
    const panel = await openTrade(/ZEC long/);
    expect(within(panel).getByTestId("trade-version-cand-skipped")).toHaveTextContent("Not taken: against the 4h trend. A skipped trade counts 0R.");
    expect(within(panel).getByTestId("trade-version-cand-r")).toHaveTextContent("0.00R");
    expect(within(panel).getByTestId("trade-version-base-r")).toHaveTextContent("+2.20R");
    await waitFor(() => expect(within(panel).getAllByTestId("candle-chart")).toHaveLength(2));
    expect(within(panel).getAllByTestId("candle-chart")[1]).toHaveAttribute("data-price-lines", "Entry|Stop");
  });

  it("shows a retry when candles fail, without losing the levels", async () => {
    candles.mockRejectedValueOnce(new Error("Candles are unavailable right now."));
    open();
    const panel = await openTrade(/BTC long/);
    await waitFor(() => expect(within(panel).getAllByTestId("error-state")).toHaveLength(2));
    expect(within(panel).queryByTestId("candle-chart")).not.toBeInTheDocument();
    expect(within(panel).getByTestId("trade-version-base")).toHaveTextContent("TP2");
    fireEvent.click(within(panel).getAllByRole("button", { name: "Retry" })[0]!);
    await waitFor(() => expect(within(panel).getAllByTestId("candle-chart")).toHaveLength(2));
  });
});

describe("Results: runs without trade detail, errors and guests", () => {
  it("shows the breakdowns and 'detail available for new runs' for an older run", async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify(detail({ lists: null }))));
    open(run({ detail: { file: FILE, trades: false } }));
    expect(await screen.findByTestId("run-detail-new-runs")).toHaveTextContent(NEW_RUNS_NOTE);
    expect(NEW_RUNS_NOTE).toContain("detail is available for new runs");
    expect(screen.getByTestId("run-breakdown-by-coin")).toBeInTheDocument();
    expect(screen.queryByTestId("run-trades-improved")).not.toBeInTheDocument();
  });

  it("fetches nothing for a locked-data run or a run with no stored result", () => {
    const view = open(run({ key: "2:x:holdout", set: "holdout", detail: null }));
    expect(screen.getByTestId("run-detail-none")).toHaveTextContent(HOLDOUT_DETAIL_NOTE);
    view.unmount();
    open(run({ detail: undefined }));
    expect(screen.getByTestId("run-detail-none")).toHaveTextContent(NO_DETAIL_NOTE);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows an error with a retry when the per-run file cannot be loaded", async () => {
    fetchMock.mockResolvedValueOnce(new Response("gone", { status: 404 }));
    open();
    const error = await screen.findByTestId("error-state");
    expect(error).toHaveTextContent("The detail of this run could not be loaded.");
    expect(screen.queryByTestId("run-breakdowns")).not.toBeInTheDocument();
    fireEvent.click(within(error).getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("run-breakdowns")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("lets a guest read lists and levels but hides the chart with a short note, without a candle read", async () => {
    guest.isGuest = true;
    open();
    const panel = await openTrade(/BTC long/);
    expect(within(panel).getByTestId("trade-compare-guest-note")).toHaveTextContent(GUEST_CHART_NOTE);
    expect(within(panel).queryByTestId("candle-chart")).not.toBeInTheDocument();
    expect(within(panel).queryByRole("radiogroup")).not.toBeInTheDocument();
    expect(candles).not.toHaveBeenCalled();
    expect(within(panel).getByTestId("trade-version-base-r")).toHaveTextContent("-1.05R");
    expect(within(panel).getByTestId("trade-version-cand")).toHaveTextContent("TP1");
    expect(screen.getByTestId("run-breakdown-by-coin")).toBeInTheDocument();
  });

  it("never draws real levels on made-up sample candles", async () => {
    candles.mockResolvedValue({ ...CANDLES, sample: true, source: "synthetic_sample" });
    open();
    const panel = await openTrade(/BTC long/);
    expect(await within(panel).findByTestId("trade-compare-guest-note")).toBeInTheDocument();
    expect(within(panel).queryByTestId("candle-chart")).not.toBeInTheDocument();
  });
});

describe("Results: the demo's sample run", () => {
  const SAMPLE_CANDLES: DayReviewCandles = { ...CANDLES, sample: true, source: "synthetic_sample" };

  it("is shown to a guest only, above the real runs, and loads the sample file", async () => {
    guest.isGuest = true;
    fetchMock.mockResolvedValue(new Response(JSON.stringify(detail({ set: "sample", fingerprint: "sample" }))));
    render(<ResearchLab data={lab([run()])} />);
    const section = screen.getByTestId("research-sample-run");
    expect(section).toHaveTextContent("Sample run (demo)");
    expect(section).toHaveTextContent("Sample data");
    await within(section).findByTestId("run-breakdown-by-coin");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]![0]).toBe(SAMPLE_RUN_URL);
  });

  it("is not shown to the owner", () => {
    render(<ResearchLab data={lab([run()])} />);
    expect(screen.queryByTestId("research-sample-run")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("draws its made-up levels on the made-up sample candles, labelled as sample data", async () => {
    guest.isGuest = true;
    fetchMock.mockResolvedValue(new Response(JSON.stringify(detail({ set: "sample", fingerprint: "sample" }))));
    candles.mockResolvedValue(SAMPLE_CANDLES);
    render(<ResearchLab data={lab([run()])} />);
    const section = screen.getByTestId("research-sample-run");
    fireEvent.click(await within(section).findByRole("button", { name: /BTC long/ }));
    const panel = await within(section).findByTestId("trade-compare");
    expect(within(panel).getByTestId("trade-compare-sample-note")).toHaveTextContent(SAMPLE_CHART_NOTE);
    expect((await within(panel).findAllByTestId("candle-chart")).length).toBe(2);
    expect(within(panel).queryByTestId("trade-compare-guest-note")).not.toBeInTheDocument();
    expect(candles).toHaveBeenCalled();
  });

  it("never draws the sample run's made-up levels on real candles", async () => {
    guest.isGuest = true;
    fetchMock.mockResolvedValue(new Response(JSON.stringify(detail({ set: "sample", fingerprint: "sample" }))));
    render(<ResearchLab data={lab([run()])} />);
    const section = screen.getByTestId("research-sample-run");
    fireEvent.click(await within(section).findByRole("button", { name: /BTC long/ }));
    const panel = await within(section).findByTestId("trade-compare");
    await waitFor(() => expect(candles).toHaveBeenCalled());
    expect(within(panel).queryByTestId("candle-chart")).not.toBeInTheDocument();
  });

  it("refuses a file that is not the sample run", async () => {
    guest.isGuest = true;
    render(<ResearchLab data={lab([run()])} />);
    const section = screen.getByTestId("research-sample-run");
    expect(await within(section).findByText(/format this page cannot read/)).toBeInTheDocument();
  });

  it("still never draws a real run's levels on sample candles for a guest", async () => {
    guest.isGuest = true;
    fetchMock.mockImplementation(async (url: string) =>
      new Response(JSON.stringify(url === SAMPLE_RUN_URL ? detail({ set: "sample", lists: null }) : detail())),
    );
    candles.mockResolvedValue(SAMPLE_CANDLES);
    open();
    const focused = screen.getByTestId("research-focused-run");
    fireEvent.click(await within(focused).findByRole("button", { name: /BTC long/ }));
    const panel = await within(focused).findByTestId("trade-compare");
    expect(within(panel).getByTestId("trade-compare-guest-note")).toBeInTheDocument();
    expect(within(panel).queryByTestId("candle-chart")).not.toBeInTheDocument();
    expect(candles).not.toHaveBeenCalled();
  });
});
