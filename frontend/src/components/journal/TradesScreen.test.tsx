import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import JournalPage from "@/app/(app)/journal/page";
import { api } from "@/lib/api";
import { readNativeActivity } from "@/lib/api/blofin-activity";
import { savedEntries } from "@/lib/api/saved-entries";
import type { BloFinSyncSnapshotItem, CanonicalJournalTradeListItem } from "@/lib/api/types";
import { activityOrganization, activityPage } from "@/test/native-activity-fixtures";
import { ageText, syncStatusText } from "./BloFinSyncLine";

let identity = { user: { id: "reader-1" }, organization: { id: activityOrganization } };
const params = new URLSearchParams();
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => identity }));
vi.mock("@/lib/api/blofin-activity", () => ({ readNativeActivity: vi.fn() }));
vi.mock("next/navigation", () => ({ useSearchParams: () => params, usePathname: () => "/journal", useRouter: () => ({ replace: vi.fn() }) }));

const trade = (over: Partial<CanonicalJournalTradeListItem>): CanonicalJournalTradeListItem => ({
  id: "t", symbol: "BTCUSDT", timeframe: "15m", direction: "long", status: "closed", result: "win",
  source: "paper_execution", exchange: "BLOFIN_DEMO", execution_lifecycle_id: "life",
  entry_time: "2026-11-01T10:00:00Z", exit_time: "2026-11-01T12:00:00Z", net_pnl: "5", fees: "0.2", ...over,
});

const snapshot = (over: Partial<BloFinSyncSnapshotItem> = {}) => ({
  synced_at: new Date(Date.now() - 2 * 60_000).toISOString(), health_status: "ok", ...over,
}) as BloFinSyncSnapshotItem;

beforeEach(() => {
  window.localStorage.clear();
  identity = { user: { id: "reader-1" }, organization: { id: activityOrganization } };
  for (const key of [...params.keys()]) params.delete(key);
  vi.mocked(readNativeActivity).mockReset().mockResolvedValue(activityPage());
  vi.spyOn(savedEntries, "list").mockResolvedValue({ items: [], total: 0 });
  vi.spyOn(api.exchange, "blofinSyncLatest").mockResolvedValue(snapshot());
  vi.spyOn(api.journal, "listTrades").mockImplementation(async (query) => {
    const bySource: Record<string, CanonicalJournalTradeListItem[]> = {
      paper_execution: [
        trade({ id: "bot-1", symbol: "ETHUSDT", exit_time: "2026-11-02T12:00:00Z" }),
        // Governed bot trades record BloFin demo on their plan, never in `exchange`.
        trade({ id: "bot-2", symbol: "ZECUSDT", exchange: null, exit_time: "2026-11-01T12:00:00Z" }),
        ...(query?.venue === "blofin_demo" ? [] : [trade({ id: "simulator", symbol: "SIMULATED", exchange: "INTERNAL" })]),
      ],
      blofin_demo_manual: [trade({ id: "mine-1", symbol: "SOLUSDT", source: "blofin_demo_manual", exchange: "BLOFIN_DEMO", execution_lifecycle_id: null, exit_time: "2026-11-03T12:00:00Z" })],
      manual_demo_test: [],
    };
    const items = bySource[query?.source ?? ""] ?? [];
    return { items, total: items.length, limit: 200, offset: 0 };
  });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("defaults to the Bot tab and lists only bot trades on BloFin demo, newest first", async () => {
  render(<JournalPage />);
  const table = await screen.findByTestId("journal-trades-table");
  expect(screen.getByRole("heading", { level: 1, name: "Trades" })).toBeInTheDocument();
  const tabs = within(screen.getByRole("radiogroup", { name: "Account" }));
  expect(tabs.getAllByRole("radio").map((r) => r.textContent)).toEqual(["Demo", "Bot", "Real money"]);
  expect(tabs.getByRole("radio", { name: "Bot" })).toHaveAttribute("aria-checked", "true");
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map((r) => within(r).getAllByRole("cell")[1]!.textContent)).toEqual([
    expect.stringContaining("ETHUSDT"),
    expect.stringContaining("ZECUSDT"),
  ]);
  expect(rows.map((r) => within(r).getAllByRole("cell")[3]!.textContent)).toEqual(["Bot", "Bot"]);
  expect(screen.queryByText(/SIMULATED/)).not.toBeInTheDocument();
  expect(screen.queryByText("SOLUSDT")).not.toBeInTheDocument();
  expect(api.journal.listTrades).toHaveBeenCalledWith({ source: "paper_execution", venue: "blofin_demo", limit: 200 });
  expect(api.journal.listTrades).not.toHaveBeenCalledWith(expect.objectContaining({ source: "blofin_demo_manual" }));
  expect(screen.queryByText(/History coverage/)).not.toBeInTheDocument();
  expect(screen.getByTestId("blofin-sync-line")).toHaveTextContent("BloFin · Synced 2 min ago");
  // Fills load only when expanded.
  expect(readNativeActivity).not.toHaveBeenCalled();
});

it("lists only my own BloFin demo trades on the Demo tab", async () => {
  params.set("account", "demo");
  render(<JournalPage />);
  const table = await screen.findByTestId("journal-trades-table");
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map((r) => within(r).getAllByRole("cell")[1]!.textContent)).toEqual([expect.stringContaining("SOLUSDT")]);
  expect(rows.map((r) => within(r).getAllByRole("cell")[3]!.textContent)).toEqual(["Mine"]);
  expect(api.journal.listTrades).toHaveBeenCalledWith({ source: "blofin_demo_manual", venue: "blofin_demo", limit: 200 });
  expect(api.journal.listTrades).toHaveBeenCalledWith({ source: "manual_demo_test", venue: "blofin_demo", limit: 200 });
  expect(api.journal.listTrades).not.toHaveBeenCalledWith(expect.objectContaining({ source: "paper_execution" }));
});

it("shows fills with contracts and their coin amount when expanded", async () => {
  render(<JournalPage />);
  const fills = await screen.findByTestId("blofin-fills");
  fills.setAttribute("open", "");
  fireEvent(fills, new Event("toggle"));
  const row = await screen.findByTestId("blofin-fill-row");
  expect(row).toHaveTextContent("BTC-USDT · Buy");
  expect(row).toHaveTextContent("0.12345679 contracts (0.00012346 BTC) @ 67,000.1235");
  expect(row).not.toHaveTextContent("123456789");
});

it("syncs BloFin and reloads the list", async () => {
  vi.spyOn(api.exchange, "blofinSync").mockResolvedValue({ snapshot: snapshot(), note: "" });
  render(<JournalPage />);
  await screen.findByTestId("journal-trades-table");
  vi.mocked(api.journal.listTrades).mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Sync" }));
  await waitFor(() => expect(api.exchange.blofinSync).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(api.journal.listTrades).toHaveBeenCalled());
});

it("says Sync failed in one line when the sync call fails", async () => {
  vi.spyOn(api.exchange, "blofinSync").mockRejectedValue(new Error("down"));
  render(<JournalPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Sync" }));
  await waitFor(() => expect(screen.getByTestId("blofin-sync-line")).toHaveTextContent("BloFin · Sync failed"));
});

it("formats sync age and state", () => {
  const now = Date.parse("2026-11-19T12:00:00Z");
  expect(ageText("2026-11-19T11:59:40Z", now)).toBe("just now");
  expect(ageText("2026-11-19T11:58:00Z", now)).toBe("2 min ago");
  expect(ageText("2026-11-19T09:00:00Z", now)).toBe("3 h ago");
  expect(ageText("2026-11-17T12:00:00Z", now)).toBe("2 d ago");
  expect(syncStatusText(null, false)).toBe("Not synced yet");
  expect(syncStatusText(snapshot({ health_status: "unavailable" }), false)).toBe("Sync failed");
});

it("clears the list when the authenticated user changes", async () => {
  const { rerender } = render(<JournalPage />);
  // Phone cards and the desktop table both render the trade.
  await screen.findAllByText("ETHUSDT");
  identity = { ...identity, user: { id: "reader-2" } };
  vi.mocked(api.journal.listTrades).mockResolvedValue({ items: [], total: 0, limit: 200, offset: 0 });
  rerender(<JournalPage />);
  await screen.findAllByText("No trades yet.");
  expect(screen.queryByText("ETHUSDT")).not.toBeInTheDocument();
});

it("shows Trades and Stats as URL tabs that keep the account; Stats follows the account tab", async () => {
  const metrics = (over: Record<string, unknown> = {}) => ({
    trade_count: 4, wins: 3, losses: 1, breakeven: 0, win_rate: 0.75, pnl_sample_count: 4,
    net_pnl_total: "42.5", gross_pnl_total: "45", expectancy: null, average_winner: null, average_loser: null,
    profit_factor: 2.5, r_sample_count: 4, average_r: 0.8, cost_sample_count: 0, fees_total: null, funding_total: null,
    slippage_total: null, total_costs: null, mfe_sample_count: 0, average_mfe_amount: null, mae_sample_count: 0,
    average_mae_amount: null, capture_sample_count: 0, available_profit_total: null, realized_on_available_total: null,
    average_realized_vs_available_pct: null, confidence: "low", warnings: [], ...over,
  });
  vi.spyOn(api.journal, "statistics").mockImplementation(async (query) => ({
    group_by: query?.group_by ?? "overall", filters: {}, overall: metrics(), total_buckets: 1, limit: 50, offset: 0,
    truncated: false, max_rows: 1000, generated_at: "2026-10-27T10:00:00Z",
    buckets: query?.group_by === "symbol"
      ? [{ key: "BTCUSDT", label: "BTCUSDT", metrics: metrics({ trade_count: 4, net_pnl_total: "-3" }) }]
      : query?.group_by === "source"
        ? [
            { key: "backtest", label: "backtest", metrics: metrics({ trade_count: 2 }) },
            { key: "paper_execution", label: "paper_execution", metrics: metrics({ trade_count: 3 }) },
          ]
        : [{ key: "nested", label: "Nested BTC", metrics: metrics() }],
  }) as never);
  render(<JournalPage />);
  const tabs = screen.getByRole("navigation", { name: "Trades views" });
  expect([...tabs.querySelectorAll("a")].map((a) => [a.textContent, a.getAttribute("href"), a.getAttribute("aria-current")])).toEqual([
    ["Trades", "/journal?account=bot", "page"],
    ["Stats", "/journal?tab=stats&account=bot", null],
  ]);
  cleanup();
  vi.mocked(api.journal.listTrades).mockClear();
  params.set("tab", "stats");
  render(<JournalPage />);
  const stats = await screen.findByTestId("trade-stats");
  expect(screen.getByRole("link", { name: "Stats" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByTestId("stats-scope")).toHaveTextContent("Bot trades (BloFin demo)");
  expect(stats).toHaveTextContent("Win rate75.0%");
  expect(stats).toHaveTextContent("Net P&L+42.50");
  expect(screen.queryByRole("region", { name: "By source" })).not.toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "By symbol" })).getByText("-3.00")).toHaveClass("text-negative");
  expect(api.journal.statistics).toHaveBeenCalledWith({ group_by: "strategy", source: "paper_execution", scope: "demo" });
  vi.mocked(api.journal.statistics).mockClear();
  cleanup();
  params.set("account", "demo");
  render(<JournalPage />);
  await screen.findByTestId("trade-stats");
  expect(api.journal.statistics).toHaveBeenCalledWith({ group_by: "strategy", source: "blofin_demo_manual", scope: "demo" });
  expect(api.journal.statistics).toHaveBeenCalledWith({ group_by: "symbol", source: "blofin_demo_manual", scope: "demo" });
  expect(api.journal.listTrades).not.toHaveBeenCalled();
});

it("says Stats are unavailable instead of showing zeros", async () => {
  vi.spyOn(api.journal, "statistics").mockRejectedValue(new Error("down"));
  params.set("tab", "stats");
  render(<JournalPage />);
  expect(await screen.findByText("Stats unavailable.")).toBeInTheDocument();
});

it("offers New demo order on the Demo tab only, on both Trades and Stats", async () => {
  params.set("account", "demo");
  render(<JournalPage />);
  expect(screen.getByRole("button", { name: "New demo order" })).toBeInTheDocument();
  cleanup();
  vi.spyOn(api.journal, "statistics").mockRejectedValue(new Error("down"));
  params.set("tab", "stats");
  render(<JournalPage />);
  expect(screen.getByRole("button", { name: "New demo order" })).toBeInTheDocument();
  cleanup();
  for (const account of ["bot", "real_money"]) {
    params.set("account", account);
    render(<JournalPage />);
    expect(screen.queryByRole("button", { name: "New demo order" })).not.toBeInTheDocument();
    cleanup();
  }
});

it("opens a saved note from ?saved= with a way back", async () => {
  vi.spyOn(savedEntries, "get").mockResolvedValue({
    id: "note-1", title: "Waited for the close", summary: "Good patience.", category: "journal", revision: 1,
    conversation_id: "c", source_message_ids: [], source_document_id: null, trade_id: null, tags: [],
    original_text: "x", created_at: "2026-11-01T10:00:00Z", updated_at: "2026-11-01T10:00:00Z", draft: null, undone: false,
  });
  params.set("saved", "note-1");
  render(<JournalPage />);
  expect(await screen.findByRole("heading", { name: "Waited for the close" })).toBeInTheDocument();
  expect(api.journal.listTrades).not.toHaveBeenCalled();
});

it("renders trades even if saved notes are still loading", async () => {
  vi.mocked(savedEntries.list).mockImplementation(() => new Promise(() => {}));
  render(<JournalPage />);
  expect(await screen.findByTestId("journal-trades-table")).toBeInTheDocument();
  expect(savedEntries.list).toHaveBeenCalledTimes(1);
});

it("remembers the last account tab when the link has none", async () => {
  window.localStorage.setItem("alphatrade.account-view", "demo");
  render(<JournalPage />);
  await screen.findByTestId("journal-trades-table");
  expect(screen.getByRole("radio", { name: "Demo" })).toHaveAttribute("aria-checked", "true");
  expect(api.journal.listTrades).toHaveBeenCalledWith({ source: "blofin_demo_manual", venue: "blofin_demo", limit: 200 });
  for (const call of vi.mocked(api.journal.listTrades).mock.calls) {
    expect(call[0]).not.toHaveProperty("account");
  }
  window.localStorage.clear();
});

it("shows only the read-only live mirror, with a Real money badge, for the real-money account", async () => {
  params.set("account", "real_money");
  vi.spyOn(api.journal, "liveMirrorStatus").mockResolvedValue({ state: "failed", updated_at: "2026-12-01T10:00:00Z" });
  vi.spyOn(api.journal, "liveAccount").mockResolvedValue({
    available: true, captured_at: "2026-12-01T10:00:00Z", total_equity_usd: "500", balances: [],
    read_status: "ok", stale: false, stale_after_seconds: 600,
    last_attempt_at: "2026-12-01T10:00:00Z", last_failure_at: null, last_error: null,
  });
  vi.mocked(api.journal.listTrades).mockImplementation(async (query) => {
    const items =
      query?.source === "blofin_live_manual"
        ? [trade({ id: "live-1", symbol: "BTCUSDT", source: "blofin_live_manual", exchange: "BLOFIN_LIVE", execution_lifecycle_id: null })]
        : [trade({ id: "leak", symbol: "LEAKUSDT" })];
    return { items, total: items.length, limit: 200, offset: 0 };
  });
  render(<JournalPage />);
  await screen.findByTestId("journal-trades-table");
  const table = screen.getByTestId("data-table");
  expect(within(table).getByText("BTCUSDT")).toBeInTheDocument();
  expect(within(table).getByTestId("real-money-badge")).toHaveTextContent("Real money");
  expect(screen.queryByText("LEAKUSDT")).not.toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Real money" })).toHaveAttribute("aria-checked", "true");
  expect(api.journal.listTrades).toHaveBeenCalledWith({
    source: "blofin_live_manual",
    account: "real_money",
    limit: 200,
  });
  expect(api.journal.listTrades).not.toHaveBeenCalledWith(expect.objectContaining({ venue: "blofin_demo" }));
  // The last read state is shown, so stale figures are visible.
  expect(await screen.findByTestId("live-mirror-status")).toHaveAttribute("data-state", "failed");
  expect(screen.getByTestId("live-mirror-status")).toHaveTextContent("Last read failed");
  expect(await screen.findByTestId("real-money-equity")).toHaveTextContent("500.00");
  // Demo-only controls stay out of the real-money view.
  expect(screen.queryByTestId("blofin-sync-line")).not.toBeInTheDocument();
});
