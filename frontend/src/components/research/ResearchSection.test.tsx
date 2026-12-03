import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ResearchPage from "@/app/(app)/research/page";
import { researchDayReviewApi } from "@/lib/api/research-day-review";

import { IDEAS_COMING_SOON, researchTab } from "./ResearchSection";

const search = vi.hoisted(() => ({ value: "" }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search.value) }));
vi.mock("lightweight-charts", () => ({
  CandlestickSeries: {},
  LineStyle: { Solid: 0, Dashed: 2 },
  createChart: () => ({
    addSeries: () => ({ setData: () => undefined, applyOptions: () => undefined, createPriceLine: () => ({}), removePriceLine: () => undefined }),
    applyOptions: () => undefined,
    subscribeClick: () => undefined,
    timeScale: () => ({ fitContent: () => undefined }),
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
  it("has three tabs and opens on Day review", async () => {
    search.value = "";
    render(<ResearchPage />);
    const nav = screen.getByRole("navigation", { name: "Research" });
    const links = [...nav.querySelectorAll("a")].map((a) => [a.textContent, a.getAttribute("href")]);
    expect(links).toEqual([
      ["Day review", "/research?tab=day"],
      ["Ideas", "/research?tab=ideas"],
      ["Results", "/research?tab=results"],
    ]);
    expect(screen.getByRole("link", { name: "Day review" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1, name: "Day review" })).toBeInTheDocument();
    expect(await screen.findByText("This day has not been reviewed yet")).toBeInTheDocument();
  });

  it("shows the coming-soon note on Ideas", () => {
    search.value = "tab=ideas";
    render(<ResearchPage />);
    expect(screen.getByTestId("ideas-coming-soon")).toHaveTextContent(IDEAS_COMING_SOON);
    expect(IDEAS_COMING_SOON).toMatch(/pre-registered and tested overnight/);
    expect(screen.queryByTestId("day-review")).not.toBeInTheDocument();
  });

  it("keeps the Research lab page under Results", () => {
    search.value = "tab=results";
    render(<ResearchPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Research lab" })).toBeInTheDocument();
    expect(screen.getByTestId("data-table")).toBeInTheDocument();
    expect(screen.queryByTestId("day-review")).not.toBeInTheDocument();
  });

  it("falls back to Day review for an unknown tab", () => {
    expect(researchTab("nope")).toBe("day");
    expect(researchTab(null)).toBe("day");
    expect(researchTab("results")).toBe("results");
  });
});
