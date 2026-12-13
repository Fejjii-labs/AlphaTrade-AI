import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ResearchPage from "@/app/(app)/research/page";
import { researchDayReviewApi } from "@/lib/api/research-day-review";
import { researchIdeasApi } from "@/lib/api/research-ideas";
import { researchWeekReviewApi } from "@/lib/api/research-week-review";
import { RESEARCH_LAB } from "@/lib/research-lab";

import { IDEAS_INTRO, researchTab } from "./ResearchSection";

const search = vi.hoisted(() => ({ value: "" }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search.value) }));
vi.mock("lightweight-charts", () => ({
  CandlestickSeries: {},
  LineStyle: { Solid: 0, Dashed: 2 },
  createChart: () => ({
    addSeries: () => ({ setData: () => undefined, applyOptions: () => undefined, createPriceLine: () => ({}), removePriceLine: () => undefined }),
    applyOptions: () => undefined,
    subscribeClick: () => undefined,
    timeScale: () => ({ fitContent: () => undefined, getVisibleRange: () => null, setVisibleRange: () => undefined, subscribeVisibleLogicalRangeChange: () => undefined }),
    remove: () => undefined,
  }),
  createSeriesMarkers: () => ({ setMarkers: () => undefined }),
}));

beforeEach(() => {
  vi.spyOn(researchDayReviewApi, "get").mockResolvedValue({
    available: false,
    sample: false,
    day: "2026-12-03",
    computed_at: null,
    final: false,
    sim_version: null,
    candle_source: null,
    ladder: null,
    summary: null,
    setups: [],
    what_if: [],
  });
});

afterEach(() => vi.restoreAllMocks());

describe("Research section", () => {
  it("has four tabs and opens on Day review", async () => {
    search.value = "";
    render(<ResearchPage />);
    const nav = screen.getByRole("navigation", { name: "Research" });
    const links = [...nav.querySelectorAll("a")].map((a) => [a.textContent, a.getAttribute("href")]);
    expect(links).toEqual([
      ["Day review", "/research?tab=day"],
      ["Week review", "/research?tab=week"],
      ["Ideas", "/research?tab=ideas"],
      ["Results", "/research?tab=results"],
    ]);
    expect(screen.getByRole("link", { name: "Day review" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1, name: "Day review" })).toBeInTheDocument();
    expect(await screen.findByText("This day has not been reviewed yet")).toBeInTheDocument();
  });

  it("shows the Ideas tab with its form, prefilled from a Day review setup", async () => {
    vi.spyOn(researchIdeasApi, "list").mockResolvedValue({ sample: false, nightly_limit: 5, watchlist: ["BTCUSDT"], ideas: [] });
    search.value = `tab=ideas&new=1&symbol=ETHUSDT&timeframe=30m&family=d_line&day=2026-11-30&setup=${"b".repeat(32)}&note=Turned+down`;
    render(<ResearchPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Ideas" })).toBeInTheDocument();
    expect(screen.getByText(IDEAS_INTRO)).toBeInTheDocument();
    expect(await screen.findByTestId("idea-form")).toBeInTheDocument();
    expect(screen.getByLabelText("Strategy")).toHaveValue("dline");
    expect(screen.getByLabelText("Timeframe (optional)")).toHaveValue("30m");
    expect(screen.getByLabelText("ETHUSDT")).toBeChecked();
    expect(screen.getByLabelText("BTCUSDT")).not.toBeChecked();
    expect(screen.getByTestId("idea-examples")).toHaveTextContent("2026-11-30 ETHUSDT 30m · Turned down");
    expect(screen.queryByTestId("day-review")).not.toBeInTheDocument();
  });

  it("opens the Week review tab, and the Ideas form takes the week's conclusions as its text", async () => {
    vi.spyOn(researchWeekReviewApi, "get").mockResolvedValue({
      available: false, sample: false, week_start: "2026-12-07", week_end: "2026-12-13", include_hand: false, computed_at: null,
      candle_source: null, after_exit_candles: 0, sim_version: null, trades: [], summary: null, candle_limit_skipped: 0,
      truncated: false, note: { text: "", updated_at: null },
    });
    search.value = "tab=week";
    const { unmount } = render(<ResearchPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Week review" })).toBeInTheDocument();
    expect(await screen.findByTestId("week-review")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Week review" })).toHaveAttribute("aria-current", "page");
    unmount();
    vi.spyOn(researchIdeasApi, "list").mockResolvedValue({ sample: false, nightly_limit: 5, watchlist: ["BTCUSDT"], ideas: [] });
    search.value = "tab=ideas&new=1&text=Week+of+7+Dec%3A+Stops+too+tight";
    render(<ResearchPage />);
    await screen.findByTestId("idea-form");
    expect(screen.getByLabelText("What should change?")).toHaveValue("Week of 7 Dec: Stops too tight");
  });

  it("keeps the Research lab page under Results and highlights a run opened from Ideas", () => {
    const run = RESEARCH_LAB.runs[0]!;
    search.value = `tab=results&run=${encodeURIComponent(run.key)}`;
    render(<ResearchPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Research lab" })).toBeInTheDocument();
    expect(screen.getByTestId("data-table")).toBeInTheDocument();
    expect(screen.getByTestId("research-focused-run")).toHaveTextContent(run.title);
    expect(screen.queryByTestId("day-review")).not.toBeInTheDocument();
  });

  it("falls back to Day review for an unknown tab", () => {
    expect(researchTab("nope")).toBe("day");
    expect(researchTab(null)).toBe("day");
    expect(researchTab("results")).toBe("results");
    expect(researchTab("week")).toBe("week");
  });
});
