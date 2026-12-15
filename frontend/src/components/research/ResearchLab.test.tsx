import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ResearchPage from "@/app/(app)/research/page";
import { RESEARCH_LAB_INTRO, ResearchLab } from "@/components/research/ResearchLab";
import {
  formatInterval,
  formatR,
  RESEARCH_LAB,
  type ResearchLabData,
  type ResearchRun,
  versionLabel,
} from "@/lib/research-lab";

function run(overrides: Partial<ResearchRun>): ResearchRun {
  return {
    key: "0:idea:dev",
    timestamp: "2026-12-03T01:00:00Z",
    title: "Idea",
    hypothesis: null,
    set: "dev",
    slippageBps: 3,
    trades: 100,
    tradesTaken: 100,
    rPerTradeBase: -0.03,
    rPerTradeCandidate: 0.04,
    diff: 0.07,
    ciLow: 0.01,
    ciHigh: 0.12,
    losersFixed: 12,
    winnersBroken: 3,
    periodsBetter: 2,
    periodsTotal: 2,
    passed: false,
    fingerprint: "abcd1234",
    ideaIds: [],
    ...overrides,
  };
}

function lab(runs: ResearchRun[]): ResearchLabData {
  return { ...RESEARCH_LAB, updated: runs[0]?.timestamp ?? null, runs };
}

// The page is the Research section; the lab log is its Results tab.
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams("tab=results") }));

const table = () => screen.getByTestId("data-table");

describe("ResearchLab", () => {
  it("shows the header, the five method steps, the pass rule and three findings", () => {
    render(<ResearchLab data={lab([])} />);
    expect(screen.getByRole("heading", { level: 1, name: "Research lab" })).toBeInTheDocument();
    expect(screen.getByText(RESEARCH_LAB_INTRO)).toBeInTheDocument();
    expect(within(screen.getByTestId("research-method")).getAllByRole("listitem")).toHaveLength(5);
    expect(screen.getByText("Tamper-evident log")).toBeInTheDocument();
    expect(screen.getByTestId("research-rule-holdout")).toHaveTextContent("95% interval above zero");
    expect(screen.getByTestId("research-rule-dev")).toHaveTextContent("at least +0.05R per trade");
    const findings = screen.getByRole("heading", { name: "Key findings" }).closest("section")!;
    expect(within(findings).getAllByRole("listitem")).toHaveLength(3);
    expect(findings).toHaveTextContent("Exits were not the weak point");
    expect(document.body.textContent?.toLowerCase()).not.toContain("crypto");
  });

  it("lists runs in the given order with idea, change, interval and pass/fail badges", () => {
    const passing = run({ key: "1:a:holdout", title: "Filter trend 4h", hypothesis: "Trend helps.", set: "holdout", passed: true });
    const failing = run({ key: "0:b:dev", title: "Stop break-even after TP1", diff: -0.0244, ciLow: -0.0598, ciHigh: 0.011, passed: false });
    render(<ResearchLab data={lab([passing, failing])} />);

    const rows = within(table()).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Filter trend 4h");
    expect(rows[0]).toHaveTextContent("Trend helps.");
    expect(rows[0]).toHaveTextContent("Unseen 2020-2023");
    expect(within(rows[0]!).getByTestId("research-result")).toHaveTextContent("Passed");
    expect(rows[1]).toHaveTextContent("-0.024R");
    expect(rows[1]).toHaveTextContent("95%: -0.060R to +0.011R");
    expect(rows[1]).toHaveTextContent("12 / 3");
    expect(within(rows[1]!).getByTestId("research-result")).toHaveTextContent("Failed");
    expect(screen.getByTestId("research-run-summary")).toHaveTextContent("2 runs · 1 passed · 1 failed");
    // The phone layout carries the same runs as cards.
    expect(screen.getAllByTestId("research-run-card")).toHaveLength(2);
  });

  it("labels each run with the trade set and baseline it was scored on", () => {
    const first = run({ key: "0:a:dev", title: "Stop break-even after TP2", setVersion: 1, baselineVersion: 1 });
    const again = run({ key: "1:a:dev", title: "Stop break-even after TP2", setVersion: 1, baselineVersion: 2 });
    const rebuilt = run({ key: "2:a:dev", title: "Stop break-even after TP2", setVersion: 2, baselineVersion: 2 });
    const unlabelled = run({ key: "3:b:dev", title: "Older export" });
    const data = { ...lab([rebuilt, again, first, unlabelled]), current: { setVersion: 2, baselineVersion: 2 } };
    render(<ResearchLab data={data} />);

    const rows = within(table()).getAllByRole("row").slice(1);
    expect(within(rows[0]!).getByTestId("research-run-version")).toHaveTextContent("Set v2 · baseline v2");
    expect(within(rows[1]!).getByTestId("research-run-version")).toHaveTextContent("Set v1 · baseline v2");
    expect(within(rows[2]!).getByTestId("research-run-version")).toHaveTextContent("Set v1 · baseline v1");
    expect(within(rows[3]!).queryByTestId("research-run-version")).toBeNull();
    // The phone cards carry the same label.
    const cards = screen.getAllByTestId("research-run-card");
    expect(within(cards[0]!).getByTestId("research-run-version")).toHaveTextContent("Set v2 · baseline v2");
    expect(screen.getByTestId("research-version-note")).toHaveTextContent(
      "runs logged now use set v2 and baseline v2",
    );
    expect(versionLabel({ setVersion: 2 })).toBeNull();
  });

  it("shows an empty state when the log has no runs", () => {
    render(<ResearchLab data={lab([])} />);
    expect(within(table()).getByText("No runs logged yet.")).toBeInTheDocument();
    expect(screen.queryAllByTestId("research-run-card")).toHaveLength(0);
    expect(screen.getByTestId("research-run-summary")).toHaveTextContent("0 runs");
  });

  it("renders the committed export, newest first, without showing ids", () => {
    render(<ResearchPage />);
    const rows = within(table()).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(RESEARCH_LAB.runs.length);
    const stamps = RESEARCH_LAB.runs.map((item) => item.timestamp);
    expect(stamps).toEqual([...stamps].sort().reverse());
    for (const item of RESEARCH_LAB.runs) {
      expect(document.body.textContent).not.toContain(item.key);
      expect(item.fingerprint).toMatch(/^[0-9a-f]{8}$/);
      expect(versionLabel(item)).toMatch(/^Set v[12] · baseline v[12]$/);
    }
  });
});

describe("formatting", () => {
  it("signs R values and intervals", () => {
    expect(formatR(0.02258)).toBe("+0.023R");
    expect(formatR(-0.00867)).toBe("-0.009R");
    expect(formatInterval(-0.03622, 0.08138)).toBe("-0.036R to +0.081R");
  });
});
