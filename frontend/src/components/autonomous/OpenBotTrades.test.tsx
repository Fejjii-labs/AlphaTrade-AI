import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import type { DemoCloseTrade, DemoCloseTradesView } from "@/lib/api/types";

import { OpenBotTrades, closeStatusText } from "./OpenBotTrades";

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
  it("is hidden for a guest and for a member who is not the owner", () => {
    const list = vi.spyOn(api.autonomous, "demoTrades").mockResolvedValue(view([trade("a")]));
    auth.organization = { id: "org", is_guest_sandbox: true };
    const { container, unmount } = render(<OpenBotTrades />);
    expect(container).toBeEmptyDOMElement();
    unmount();
    auth.organization = { id: "org" };
    auth.membershipRole = "trader";
    expect(render(<OpenBotTrades />).container).toBeEmptyDOMElement();
    expect(list).not.toHaveBeenCalled();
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
