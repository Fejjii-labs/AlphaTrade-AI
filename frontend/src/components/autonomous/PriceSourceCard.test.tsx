import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import type { PriceSourceView } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { priceSourceStatus } from "@/lib/price-source";

import { PriceSourceCard } from "./PriceSourceCard";

const auth = { membershipRole: "owner" as string | null, organization: { id: "org" } as Record<string, unknown> };
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));

const BAN = "2026-12-07T00:30:12Z";
const BACK = "2026-12-07T02:34:05Z";

const view = (overrides: Partial<PriceSourceView> = {}): PriceSourceView => ({
  state: "binance",
  since: BACK,
  reason: null,
  backup_coins: [],
  checked_at: "2026-12-07T09:00:00Z",
  simulation: false,
  switches: [],
  ...overrides,
});

const NIGHT = [
  { at: BACK, from_source: "bybit" as const, to_source: "binance" as const, reason: "recovered" as const, coins: [] },
  { at: BAN, from_source: "binance" as const, to_source: "bybit" as const, reason: "banned" as const, coins: [] },
];

beforeEach(() => {
  auth.membershipRole = "owner";
  auth.organization = { id: "org" };
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("PriceSourceCard", () => {
  it("shows Binance with since when and last night's switches", async () => {
    vi.spyOn(api.autonomous, "priceSource").mockResolvedValue(view({ switches: NIGHT }));
    render(<PriceSourceCard />);
    expect(await screen.findByText("Binance")).toBeInTheDocument();
    expect(screen.getByTestId("price-source")).toHaveAttribute("data-tone", "ok");
    expect(screen.getByText(`since ${formatDateTime(BACK)}`)).toBeInTheDocument();
    const rows = [...screen.getByTestId("price-source-switches").querySelectorAll("li")].map((li) => li.textContent);
    expect(rows).toEqual([
      `${formatDateTime(BACK)} · Bybit (backup) → Binance · Binance working again`,
      `${formatDateTime(BAN)} · Binance → Bybit (backup) · Binance blocked this server`,
    ]);
    expect(screen.queryByTestId("price-source-simulation")).not.toBeInTheDocument();
  });

  it("shows the Bybit backup and why", async () => {
    vi.spyOn(api.autonomous, "priceSource").mockResolvedValue(
      view({ state: "bybit", since: BAN, reason: "rate_limited", switches: NIGHT.slice(1) }),
    );
    render(<PriceSourceCard />);
    expect(await screen.findByText("Bybit (backup)")).toBeInTheDocument();
    expect(screen.getByTestId("price-source")).toHaveAttribute("data-tone", "warn");
    expect(screen.getByText(`Binance limited requests · since ${formatDateTime(BAN)}`)).toBeInTheDocument();
  });

  it("names the coins when only some are on the backup", () => {
    const status = priceSourceStatus(view({ state: "mixed", reason: "banned", since: null, backup_coins: ["BTC", "SOL"] }));
    expect(status.text).toBe("Bybit (backup) for BTC, SOL · Binance for the other coins");
    expect(status.detail).toBe("Binance blocked this server");
  });

  it("says Unknown for a stale report, with when the bot last reported", async () => {
    vi.spyOn(api.autonomous, "priceSource").mockResolvedValue(
      view({ state: "unknown", since: null, checked_at: new Date(Date.now() - 3 * 3600_000).toISOString(), switches: NIGHT }),
    );
    render(<PriceSourceCard />);
    expect(await screen.findByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("The bot has not reported its price source since 3 h ago.")).toBeInTheDocument();
    expect(screen.queryByText("Binance")).not.toBeInTheDocument();
    expect(screen.getByTestId("price-source-switches")).toBeInTheDocument();
  });

  it("says it couldn't load the price source when the request fails", async () => {
    vi.spyOn(api.autonomous, "priceSource").mockRejectedValue(new Error("offline"));
    render(<PriceSourceCard />);
    expect(await screen.findByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("Couldn't load the price source.")).toBeInTheDocument();
    expect(screen.queryByText(/has not reported/)).not.toBeInTheDocument();
  });

  it("is never green while Binance refuses reads and no coin has moved yet", () => {
    const switching = priceSourceStatus(view({ state: "switching", reason: "banned", since: null }));
    expect(switching).toEqual({ tone: "warn", text: "Switching to Bybit (backup)", detail: "Binance blocked this server" });
    const paused = priceSourceStatus(view({ state: "paused", reason: "rate_limited", since: null }));
    expect(paused.tone).toBe("down");
    expect(paused.text).toBe("Paused");
  });

  it("does not call refused coins Binance, and counts coins that did not fit", () => {
    const status = priceSourceStatus(
      view({ state: "mixed", reason: "banned", since: null, backup_coins: ["BTC", "ETH"], backup_coin_count: 5, others_paused: true }),
    );
    expect(status.text).toBe("Bybit (backup) for BTC, ETH +3 more · other coins paused");
  });

  it("refreshes every 30 s while visible and pauses while hidden", async () => {
    vi.useFakeTimers();
    try {
      const spy = vi.spyOn(api.autonomous, "priceSource").mockResolvedValue(view());
      render(<PriceSourceCard />);
      await vi.advanceTimersByTimeAsync(0);
      expect(spy).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(30_000);
      expect(spy).toHaveBeenCalledTimes(2);

      const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(120_000);
      expect(spy).toHaveBeenCalledTimes(2);

      visibility.mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
      expect(spy).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("labels the guest demo's sample as a simulation", async () => {
    auth.membershipRole = "owner";
    auth.organization = { id: "guest", is_guest_sandbox: true };
    vi.spyOn(api.autonomous, "priceSource").mockResolvedValue(view({ simulation: true, switches: NIGHT }));
    render(<PriceSourceCard />);
    expect(await screen.findByTestId("price-source-simulation")).toHaveTextContent("Simulation · sample data, not real");
    expect(screen.getByText("Binance")).toBeInTheDocument();
  });

  it("is hidden from a non-owner", () => {
    auth.membershipRole = "trader";
    const spy = vi.spyOn(api.autonomous, "priceSource");
    render(<PriceSourceCard />);
    expect(screen.queryByText("Price source")).not.toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();
  });

  it("uses plain words only: no codes or ids", () => {
    for (const state of ["binance", "bybit", "mixed", "paused", "switching", "unknown"] as const) {
      const status = priceSourceStatus(view({ state, reason: "on_hold" }));
      expect(`${status.text} ${status.detail ?? ""}`).not.toMatch(/_|usdm|perpetual|http|418|429/i);
    }
  });
});
