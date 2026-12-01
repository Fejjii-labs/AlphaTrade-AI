import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readNativeActivity } from "@/lib/api/blofin-activity";
import { demoAccountApi, type DashboardDemoAccount } from "@/lib/api/dashboard-demo-account";
import { activityOrganization, activityPage } from "@/test/native-activity-fixtures";
import { describeSafetyPosture } from "@/components/workflows/safetyPostureDisplay";
import { TraderDashboardView, type TraderDashboardData } from "./TraderDashboardView";

let identity = { user: { id: "reader-1" }, organization: { id: activityOrganization } };
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => identity }));
vi.mock("@/lib/api/blofin-activity", () => ({ readNativeActivity: vi.fn() }));
vi.mock("@/lib/api/dashboard-demo-account", () => ({ demoAccountApi: { latest: vi.fn(), refresh: vi.fn() } }));
vi.mock("./AttentionCard", () => ({
  AttentionCard: () => <section data-testid="dashboard-attention" />,
  AttentionBadge: () => <a data-testid="dashboard-strip-alerts" href="/settings/alerts">2 alerts</a>,
}));
const performanceInstances = vi.hoisted(() => ({ next: 0 }));
vi.mock("./performance/PerformanceDashboard", async () => {
  const { useState } = await import("react");
  return {
    PerformanceDashboard: ({ scope, source }: { scope?: string; source?: string }) => {
      const [instance] = useState(() => (performanceInstances.next += 1));
      return <span data-testid="performance-instance" data-scope={scope} data-source={source ?? ""}>{instance}</span>;
    },
  };
});
vi.mock("@/components/settings/ManualDemoTest", () => ({ ManualDemoTest: () => null }));

const unavailable = { available: false, data: null, error: null, fallbackUsed: false };
const data: TraderDashboardData = { portfolio: unavailable, summary: unavailable,
  watcher: unavailable, market: unavailable, alerts: unavailable,
  journal: { available: true, error: null, fallbackUsed: false, data: { items: [{
    id: "internal-simulated", symbol: "SIMULATED", timeframe: "1h", direction: "long", status: "closed", result: "win", source: "paper_execution", exchange: "BLOFIN_DEMO",
  }], total: 1, limit: 50, offset: 0 } } };
const account: DashboardDemoAccount = { venue: "BLOFIN_DEMO", read_only: true, account_id: "account-one", status: "ok", can_refresh: false,
  snapshot_id: "synthetic", synced_at: "2026-10-10T10:00:00Z", expires_at: null, total_equity_usd: "1234.50",
  refresh_error: null, last_attempt_at: null, balances: [], positions: [], balances_truncated: false,
  positions_truncated: false, position_count: 0, message: "Saved native snapshot" };

beforeEach(() => {
  identity = { user: { id: "reader-1" }, organization: { id: activityOrganization } };
  vi.mocked(readNativeActivity).mockReset().mockResolvedValue(activityPage());
  vi.mocked(demoAccountApi.latest).mockReset().mockResolvedValue(account);
});
afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("Dashboard native integration", () => {
  it("shows simplified native activity and keeps internal simulator records out of BloFin", async () => {
    render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    await screen.findByTestId("native-activity-row");
    expect(screen.getByTestId("native-activity-last-synced")).toBeInTheDocument();
    expect(screen.queryByTestId("native-activity-statistics")).not.toBeInTheDocument();
    expect(screen.queryByText("History coverage & age")).not.toBeInTheDocument();
    expect(screen.queryByText(/SIMULATED/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Other views" }), { target: { value: "paper" } });
    expect(screen.queryByTestId("native-activity")).not.toBeInTheDocument();
    expect(screen.getByText(/SIMULATED/)).toBeInTheDocument();
    expect(demoAccountApi.refresh).not.toHaveBeenCalled();
  });

  it("clears both native history and balance caches when the authenticated account context changes", async () => {
    const { rerender } = render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    await screen.findByTestId("native-activity-row");
    expect(screen.getByTestId("dashboard-equity")).toHaveTextContent("1,234.5");
    identity = { ...identity, user: { id: "reader-2" } };
    vi.mocked(readNativeActivity).mockResolvedValue(activityPage({ items: [] }));
    vi.mocked(demoAccountApi.latest).mockResolvedValue({ ...account, account_id: "account-two", status: "inactive", total_equity_usd: null });
    rerender(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    expect(screen.queryByTestId("native-activity-row")).not.toBeInTheDocument();
    expect(screen.getByTestId("dashboard-equity")).not.toHaveTextContent("1,234.5");
    await screen.findByText("No fills yet.");
  });

  it("remounts the performance dashboard when the account context changes", () => {
    const view = () => <TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />;
    const { rerender } = render(view());
    const first = screen.getByTestId("performance-instance").textContent;
    rerender(view());
    expect(screen.getByTestId("performance-instance").textContent).toBe(first);
    identity = { ...identity, user: { id: "reader-2" } };
    rerender(view());
    expect(screen.getByTestId("performance-instance").textContent).not.toBe(first);
  });

  it("drives performance and the account block from one venue control", async () => {
    render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    expect(screen.queryByRole("combobox", { name: "Dashboard account" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("radiogroup")).toHaveLength(1);
    expect(screen.getByTestId("performance-instance")).toHaveAttribute("data-scope", "demo");
    await screen.findByTestId("native-activity-row");
    fireEvent.change(screen.getByRole("combobox", { name: "Other views" }), { target: { value: "paper" } });
    expect(screen.getByTestId("performance-instance")).toHaveAttribute("data-scope", "paper");
    expect(screen.queryByTestId("native-activity")).not.toBeInTheDocument();
    expect(screen.getByText("Internal simulator")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Other trade scopes" })).not.toBeInTheDocument();
  });

  it("shows an alerts link in the status strip instead of the Attention and Daily Review cards", () => {
    render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    const strip = screen.getByTestId("dashboard-status-strip");
    expect(strip).toContainElement(screen.getByTestId("dashboard-strip-alerts"));
    expect(screen.getByTestId("dashboard-strip-alerts")).toHaveAttribute("href", "/settings/alerts");
    expect(screen.queryByTestId("dashboard-attention")).not.toBeInTheDocument();
    expect(screen.queryByTestId("dashboard-daily-review")).not.toBeInTheDocument();
    expect(screen.queryByText("Daily Review")).not.toBeInTheDocument();
  });

  it("keeps the header to the title and its two actions", () => {
    render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    expect(screen.getByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Agent" })).toHaveAttribute("href", "/agent");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
    expect(screen.queryByText(/Journal performance, BloFin demo account/)).not.toBeInTheDocument();
  });

  it("shows Demo, Bot and Real money tabs, defaulting to Bot", async () => {
    window.localStorage.clear();
    render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    const tabs = within(screen.getByRole("radiogroup", { name: "Account" }));
    expect(tabs.getAllByRole("radio").map((r) => r.textContent)).toEqual(["Demo", "Bot", "Real money"]);
    expect(tabs.getByRole("radio", { name: "Bot" })).toHaveAttribute("aria-checked", "true");
    const perf = () => screen.getByTestId("performance-instance");
    expect(perf()).toHaveAttribute("data-scope", "demo");
    expect(perf()).toHaveAttribute("data-source", "paper_execution");
    fireEvent.click(tabs.getByRole("radio", { name: "Demo" }));
    expect(perf()).toHaveAttribute("data-source", "blofin_demo_manual");
    // The demo account card and activity belong to both the Demo and Bot tabs.
    await screen.findByTestId("native-activity-row");
    fireEvent.click(tabs.getByRole("radio", { name: "Real money" }));
    expect(perf()).toHaveAttribute("data-scope", "real_money");
    // The last tab is remembered for the next visit.
    expect(window.localStorage.getItem("alphatrade.account-view")).toBe("real_money");
  });

  it("keeps real money out of the demo view and shows it only when picked", async () => {
    render(<TraderDashboardView data={data} posture={describeSafetyPosture("paper", false)} />);
    await screen.findByTestId("native-activity-row");
    expect(screen.queryByTestId("dashboard-real-money")).not.toBeInTheDocument();
    expect(screen.getByTestId("performance-instance")).toHaveAttribute("data-scope", "demo");
    fireEvent.click(screen.getByRole("radio", { name: "Real money" }));
    const real = screen.getByTestId("dashboard-real-money");
    expect(real).toContainElement(screen.getByTestId("real-money-account-card"));
    expect(real).toHaveTextContent("Real money");
    expect(screen.getByTestId("performance-instance")).toHaveAttribute("data-scope", "real_money");
    // The demo account card and activity are not shown beside real-money figures.
    expect(screen.queryByTestId("native-activity")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Demo" }));
    expect(screen.queryByTestId("dashboard-real-money")).not.toBeInTheDocument();
    expect(screen.getByTestId("performance-instance")).toHaveAttribute("data-scope", "demo");
  });
});
