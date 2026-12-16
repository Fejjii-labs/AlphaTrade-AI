import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { api } from "@/lib/api";
import type { DemoCloseTrade, DemoCloseTradesView } from "@/lib/api/types";

import { OpenBotTrades, closeStatusText } from "./OpenBotTrades";
import { CLOSE_SIMULATION_NOTE, SIMULATED_CYCLE_MS } from "./OpenBotTradesSimulation";

const auth = { membershipRole: "owner" as string | null, organization: { id: "org" } as Record<string, unknown> };
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));

const trade = (id: string, overrides: Partial<DemoCloseTrade> = {}): DemoCloseTrade => ({
  command_id: id,
  journal_trade_id: `j-${id}`,
  symbol: "SOLUSDT",
  direction: "LONG",
  close_status: "none",
  close_reason: null,
  ...overrides,
});

const view = (items: DemoCloseTrade[], enabled = true): DemoCloseTradesView => ({ enabled, items });

beforeEach(() => {
  auth.membershipRole = "owner";
  auth.organization = { id: "org" };
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("OpenBotTrades", () => {
  it("is hidden for a member who is not the owner", () => {
    const list = vi.spyOn(api.autonomous, "demoTrades").mockResolvedValue(view([trade("a")]));
    auth.membershipRole = "trader";
    expect(render(<OpenBotTrades />).container).toBeEmptyDOMElement();
    expect(list).not.toHaveBeenCalled();
  });

  it("shows a guest a labelled simulation on sample trades and never calls the API", async () => {
    const list = vi.spyOn(api.autonomous, "demoTrades").mockResolvedValue(view([trade("a")]));
    const one = vi.spyOn(api.autonomous, "closeDemoTrade");
    const all = vi.spyOn(api.autonomous, "closeAllDemoTrades");
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    auth.organization = { id: "org", is_guest_sandbox: true };
    vi.useFakeTimers();
    try {
      render(<OpenBotTrades />);
      const card = screen.getByTestId("open-bot-trades-simulation");
      expect(card).toHaveTextContent("Open bot trades (sample)");
      expect(card).toHaveTextContent(CLOSE_SIMULATION_NOTE);
      expect(screen.queryByTestId("open-bot-trades")).not.toBeInTheDocument();

      fireEvent.click(screen.getByTestId("close-now-sim-btc"));
      const dialog = screen.getByTestId("close-now-confirm");
      expect(dialog).toHaveTextContent("Close BTC long now?");
      expect(dialog).toHaveTextContent("nothing is sent");
      fireEvent.click(within(dialog).getByTestId("close-now-confirm-confirm"));
      expect(screen.getByTestId("sim-status-sim-btc")).toHaveTextContent("Closing: waiting for the next bot cycle");
      expect(screen.getByTestId("close-now-sim-btc")).toBeDisabled();
      act(() => vi.advanceTimersByTime(SIMULATED_CYCLE_MS));
      expect(screen.getByTestId("sim-status-sim-btc")).toHaveTextContent("(simulation)");

      fireEvent.click(screen.getByTestId("close-all-bot-trades"));
      fireEvent.click(within(screen.getByTestId("close-now-confirm")).getByTestId("close-now-confirm-confirm"));
      act(() => vi.advanceTimersByTime(SIMULATED_CYCLE_MS));
      expect(screen.getByTestId("sim-status-sim-tao")).toHaveTextContent("(simulation)");
      expect(screen.getByTestId("close-all-bot-trades")).toBeDisabled();

      fireEvent.click(screen.getByTestId("sim-reset"));
      expect(screen.getByTestId("close-now-sim-btc")).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
    expect(list).not.toHaveBeenCalled();
    expect(one).not.toHaveBeenCalled();
    expect(all).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("the simulation imports no API client", () => {
    const source = readFileSync(join(__dirname, "OpenBotTradesSimulation.tsx"), "utf8");
    expect(source).not.toMatch(/from "@\/lib\/api/);
    expect(source).not.toMatch(/\bfetch\(/);
  });

  it("offers reset only once every sample trade is closed, and a reset mid-cycle cannot be overtaken", () => {
    auth.organization = { id: "org", is_guest_sandbox: true };
    vi.useFakeTimers();
    try {
      render(<OpenBotTrades />);
      fireEvent.click(screen.getByTestId("close-all-bot-trades"));
      fireEvent.click(within(screen.getByTestId("close-now-confirm")).getByTestId("close-now-confirm-confirm"));
      expect(screen.queryByTestId("sim-reset")).not.toBeInTheDocument();
      act(() => vi.advanceTimersByTime(SIMULATED_CYCLE_MS));
      fireEvent.click(screen.getByTestId("sim-reset"));
      act(() => vi.advanceTimersByTime(SIMULATED_CYCLE_MS * 2));
      expect(screen.getByTestId("close-now-sim-btc")).toBeEnabled();
      expect(screen.getByTestId("close-now-sim-tao")).toBeEnabled();

      // A trade closed on its own, then reset while the other is still closing: nothing jumps.
      fireEvent.click(screen.getByTestId("close-now-sim-btc"));
      fireEvent.click(within(screen.getByTestId("close-now-confirm")).getByTestId("close-now-confirm-confirm"));
      expect(screen.queryByTestId("sim-reset")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks for confirmation, then requests the close of one trade", async () => {
    vi.spyOn(api.autonomous, "demoTrades")
      .mockResolvedValueOnce(view([trade("a"), trade("b", { symbol: "BTCUSDT", direction: "SHORT" })]))
      .mockResolvedValue(view([trade("a", { close_status: "requested" }), trade("b", { symbol: "BTCUSDT" })]));
    const close = vi.spyOn(api.autonomous, "closeDemoTrade").mockResolvedValue(trade("a", { close_status: "requested" }));
    render(<OpenBotTrades />);
    fireEvent.click(await screen.findByTestId("close-now-a"));
    const dialog = screen.getByTestId("close-now-confirm");
    expect(dialog).toHaveTextContent("Close SOLUSDT long now?");
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByTestId("close-now-confirm-confirm"));
    await waitFor(() => expect(close).toHaveBeenCalledWith("a"));
    await waitFor(() => expect(screen.getByTestId("close-now-a")).toBeDisabled());
    expect(screen.getByTestId("open-bot-trades")).toHaveTextContent("Closing: waiting for the next bot cycle");
  });

  it("cancel sends nothing", async () => {
    vi.spyOn(api.autonomous, "demoTrades").mockResolvedValue(view([trade("a")]));
    const all = vi.spyOn(api.autonomous, "closeAllDemoTrades").mockResolvedValue([]);
    render(<OpenBotTrades />);
    fireEvent.click(await screen.findByTestId("close-all-bot-trades"));
    expect(screen.getByTestId("close-now-confirm")).toHaveTextContent("Close all bot trades now?");
    fireEvent.click(screen.getByTestId("close-now-confirm-cancel"));
    expect(screen.queryByTestId("close-now-confirm")).toBeNull();
    expect(all).not.toHaveBeenCalled();
  });

  it("closes all bot trades after confirmation", async () => {
    vi.spyOn(api.autonomous, "demoTrades").mockResolvedValue(view([trade("a"), trade("b")]));
    const all = vi.spyOn(api.autonomous, "closeAllDemoTrades").mockResolvedValue([]);
    render(<OpenBotTrades />);
    fireEvent.click(await screen.findByTestId("close-all-bot-trades"));
    fireEvent.click(screen.getByTestId("close-now-confirm-confirm"));
    await waitFor(() => expect(all).toHaveBeenCalledTimes(1));
  });

  it("says when the bot does not manage demo exits or nothing is open", async () => {
    vi.spyOn(api.autonomous, "demoTrades").mockResolvedValue(view([], false));
    render(<OpenBotTrades />);
    expect(await screen.findByText("Close now is off: the bot does not manage demo exits.")).toBeInTheDocument();
  });

  it("words each close state", () => {
    expect(closeStatusText(trade("a"))).toBeNull();
    expect(closeStatusText(trade("a", { close_status: "sent" }))).toBe("Closing: the bot's close order is on BloFin");
    expect(closeStatusText(trade("a", { close_status: "refused", close_reason: "unexplained_order" }))).toContain(
      "Close refused",
    );
  });
});
