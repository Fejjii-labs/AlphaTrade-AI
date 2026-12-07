import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import type { TelegramAlertItem, TelegramInstructionItem, TelegramInstructionsView } from "@/lib/api/types";

import {
  TelegramInstructionsCard,
  alertStateText,
  instructionRouteText,
  instructionStateText,
} from "./TelegramInstructionsCard";

const auth = { membershipRole: "owner" as string | null, organization: { id: "org" } as Record<string, unknown> };
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));

const item = (id: string, overrides: Partial<TelegramInstructionItem> = {}): TelegramInstructionItem => ({
  id,
  message: "long ETH now sl 3120",
  coin: "ETH",
  side: "long",
  entry: "now",
  stop: "3120",
  targets: ["3185", "3240"],
  conditions: [],
  state: "entered",
  reason: null,
  received_at: "2026-12-06T14:00:00Z",
  expires_at: "2026-12-07T00:00:00Z",
  latency_ms: 400,
  ...overrides,
});

const view = (overrides: Partial<TelegramInstructionsView> = {}): TelegramInstructionsView => ({
  enabled: true,
  simulation: false,
  items: [],
  example: [],
  ...overrides,
});

beforeEach(() => {
  auth.membershipRole = "owner";
  auth.organization = { id: "org" };
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("TelegramInstructionsCard", () => {
  it("lists the owner's real instructions with state, reason and latency", async () => {
    vi.spyOn(api.autonomous, "telegramInstructions").mockResolvedValue(
      view({
        items: [
          item("a"),
          item("b", {
            coin: "BTC",
            side: "short",
            entry: "rises to 98500",
            stop: "99200",
            conditions: ["volume slows", "no big pump/dump"],
            state: "skipped",
            reason: "price sliced through the level (no exhaustion)",
            latency_ms: null,
          }),
        ],
      }),
    );
    render(<TelegramInstructionsCard />);
    const list = await screen.findByTestId("telegram-instructions");
    expect(list).toHaveTextContent("ETH long · now");
    expect(list).toHaveTextContent("Entered in 0.4 s");
    expect(list).toHaveTextContent("Stop 3120 · TP 3185 / 3240");
    expect(list).toHaveTextContent("BTC short · rises to 98500");
    expect(list).toHaveTextContent("Skipped: price sliced through the level");
    expect(list).toHaveTextContent("only if volume slows, no big pump/dump");
    expect(screen.queryByTestId("telegram-instructions-simulation")).toBeNull();
    expect(screen.queryByTestId("telegram-example")).toBeNull();
  });

  it("labels the guest sandbox as a simulation and shows the sample exchange", async () => {
    auth.organization = { id: "org", is_guest_sandbox: true };
    vi.spyOn(api.autonomous, "telegramInstructions").mockResolvedValue(
      view({
        simulation: true,
        items: [item("a")],
        example: [
          { speaker: "owner", text: "long ETH now sl 3120", button: null },
          { speaker: "bot", text: "✅ Armed: ETH long", button: "Cancel" },
          { speaker: "bot", text: "✅ Entered: ETH long in 0.4 s", button: null },
        ],
      }),
    );
    render(<TelegramInstructionsCard />);
    expect(await screen.findByTestId("telegram-instructions-simulation")).toHaveTextContent(
      "Simulation · sample data, not real trades",
    );
    const example = screen.getByTestId("telegram-example");
    expect(example).toHaveTextContent("long ETH now sl 3120");
    expect(example).toHaveTextContent("Cancel");
    expect(example).toHaveTextContent("Entered: ETH long in 0.4 s");
  });

  it("says when there is nothing yet, and when the feature is off", async () => {
    const spy = vi.spyOn(api.autonomous, "telegramInstructions").mockResolvedValue(view());
    const { unmount } = render(<TelegramInstructionsCard />);
    expect(await screen.findByTestId("telegram-instructions")).toHaveTextContent("No Telegram instructions yet.");
    unmount();
    spy.mockResolvedValue(view({ enabled: false }));
    render(<TelegramInstructionsCard />);
    expect(await screen.findByTestId("telegram-instructions")).toHaveTextContent("Telegram trade instructions are off.");
  });

  it("is hidden for a member who is not the owner", () => {
    auth.membershipRole = "trader";
    const spy = vi.spyOn(api.autonomous, "telegramInstructions").mockResolvedValue(view());
    expect(render(<TelegramInstructionsCard />).container).toBeEmptyDOMElement();
    expect(spy).not.toHaveBeenCalled();
  });

  it("shows whether a level rests on BloFin or is watched by the bot", async () => {
    vi.spyOn(api.autonomous, "telegramInstructions").mockResolvedValue(
      view({
        items: [
          item("v", { entry: "rises to 3300", route: "venue", state: "watching", latency_ms: null }),
          item("w", { entry: "falls to 3100", route: "bot", state: "watching", latency_ms: null }),
          item("f", { entry: "rises to 3300", route: "venue", state: "entered", latency_ms: 37 }),
        ],
      }),
    );
    render(<TelegramInstructionsCard />);
    const list = await screen.findByTestId("telegram-instructions");
    const routes = screen.getAllByTestId("telegram-instruction-route").map((node) => node.textContent);
    expect(routes).toEqual(["on BloFin", "watched by bot", "on BloFin"]);
    expect(list).toHaveTextContent("Filled on BloFin in 37 ms");
  });

  it("route text", () => {
    expect(instructionRouteText(item("x", { route: "venue" }))).toBe("on BloFin");
    expect(instructionRouteText(item("x", { route: "bot" }))).toBe("watched by bot");
    expect(instructionRouteText(item("x"))).toBeNull();
  });

  it("lists market alerts (notify only) and their state", async () => {
    const alert = (id: string, overrides: Partial<TelegramAlertItem> = {}): TelegramAlertItem => ({
      id,
      message: "tell me when SOL hits 145",
      coin: "SOL",
      watch: "SOL rises to $145",
      repeat: false,
      state: "watching",
      sent: 0,
      received_at: "2026-12-07T14:00:00Z",
      expires_at: "2026-12-07T23:59:59Z",
      ...overrides,
    });
    vi.spyOn(api.autonomous, "telegramInstructions").mockResolvedValue(
      view({
        alerts_enabled: true,
        alerts: [
          alert("a"),
          alert("b", { watch: "HYPE volume spike (5m)", repeat: true, sent: 3 }),
        ],
      }),
    );
    render(<TelegramInstructionsCard />);
    const alerts = await screen.findByTestId("telegram-alerts");
    expect(alerts).toHaveTextContent("Alerts · notify only, never trade");
    expect(alerts).toHaveTextContent("🔔 SOL rises to $145");
    expect(alerts).toHaveTextContent("Watching · once");
    expect(alerts).toHaveTextContent("Watching · every time · sent 3×");
    // With alerts and no trade instructions, the empty-trades line is not shown.
    expect(screen.getByTestId("telegram-instructions")).not.toHaveTextContent("No Telegram instructions yet.");
    expect(alertStateText(alert("x", { state: "sent" }))).toBe("Sent · once");
  });

  it("state text", () => {
    expect(instructionStateText(item("x", { state: "watching", latency_ms: null }))).toBe("Watching");
    expect(instructionStateText(item("x", { state: "refused", reason: "Telegram trading was off" }))).toBe(
      "Not armed: Telegram trading was off",
    );
  });
});
