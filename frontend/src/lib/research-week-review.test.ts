import { describe, expect, it } from "vitest";

import type { WeekTrade } from "@/lib/api/research-week-review";
import { prefillFromParams } from "@/lib/research-ideas";

import {
  currentWeekStart,
  formatPnl,
  formatR,
  ideaFromNoteHref,
  mondayOf,
  shiftWeek,
  tradeMarkers,
  tradePriceLines,
  weekLabel,
  whatIfLines,
} from "./research-week-review";

const trade = (over: Partial<WeekTrade> = {}): WeekTrade => ({
  key: "k1",
  kind: "bot",
  symbol: "BTCUSDT",
  direction: "long",
  strategy: "Nested",
  timeframe: "30m",
  status: "closed",
  entry_time: "2026-12-08T10:00:00Z",
  entry_price: "100",
  stop: "98",
  targets: [{ label: "TP1", price: "103" }, { label: "TP2", price: "106" }],
  exit_time: "2026-12-08T10:12:00Z",
  exit_price: "98",
  exit_reason: "stop_loss",
  r: -1,
  net_pnl: "-10",
  fills: [],
  what_if: {
    status: "ok",
    reason: null,
    mfe_r: 0.21,
    mae_r: -1.1,
    targets: [
      { label: "TP1", price: "103", r: 1.5, reached: "after_exit", reached_at: "2026-12-08T10:50:00Z" },
      { label: "TP2", price: "106", r: 3, reached: "not_reached", reached_at: null },
    ],
    after_exit: { candles: 48, complete: true, best_r: 1.8, worst_r: -1.5 },
    wider_stop: { status: "found", stop_r: 1.51, stop_price: "96.98", tp1_r_at_wider_stop: 0.99, tp1_r_at_planned_stop: 1.5 },
    ran_further_r: null,
  },
  ...over,
});

describe("week maths", () => {
  it("finds the Monday of any day and moves by weeks", () => {
    expect(mondayOf("2026-12-13")).toBe("2026-12-07"); // a Sunday
    expect(mondayOf("2026-12-07")).toBe("2026-12-07");
    expect(mondayOf("2026-12-10")).toBe("2026-12-07");
    expect(shiftWeek("2026-12-07", -1)).toBe("2026-11-30");
    expect(shiftWeek("2026-12-28", 1)).toBe("2027-01-04");
    expect(currentWeekStart(new Date("2026-12-13T23:59:00Z"))).toBe("2026-12-07");
    expect(weekLabel("2026-12-07")).toBe("7 Dec – 13 Dec 2026");
  });

  it("formats R and money with a real minus sign", () => {
    expect(formatR(1.5)).toBe("+1.50 R");
    expect(formatR(-0.2)).toBe("−0.20 R");
    expect(formatR(null)).toBe("–");
    expect(formatPnl("-10")).toBe("−10.00");
    expect(formatPnl("1234.5")).toBe("+1,234.50");
  });
});

describe("chart overlays", () => {
  it("draws the entry, stop and each take-profit", () => {
    expect(tradePriceLines(trade()).map((l) => l.title)).toEqual(["Entry", "Stop", "TP1", "TP2"]);
  });

  it("marks the entry and the exit, or the recorded fills instead of a second exit marker", () => {
    expect(tradeMarkers(trade(), "30m").map((m) => m.text)).toEqual(["Entry", "Exit"]);
    const filled = trade({ fills: [{ kind: "tp1", time: "2026-12-08T10:30:00Z", price: "103" }, { kind: "stop", time: "2026-12-08T11:00:00Z", price: "98" }] });
    expect(tradeMarkers(filled, "30m").map((m) => m.text)).toEqual(["Entry", "TP1", "Stop"]);
  });
});

describe("what-if lines", () => {
  it("says it in plain words, with N and the wider stop", () => {
    const lines = whatIfLines(trade(), 48);
    const text = lines.map((l) => `${l.label}: ${l.text}`).join("\n");
    expect(text).toContain("Best move in your favour: +0.21 R before the exit");
    expect(text).toContain("Worst move against it: −1.10 R");
    expect(text).toContain("TP1 (+1.50 R): reached after the exit (8 Dec 10:50 UTC)");
    expect(text).toContain("TP2 (+3.00 R): not reached in the next 48 candles");
    expect(text).toContain("1.51 R away (price 96.98) would have survived until price reached TP1");
    expect(text).toContain("TP1 would then pay +0.99 R instead of +1.50 R");
    expect(text).not.toMatch(/_|undefined/);
  });

  it("explains an unavailable trade and a winner's extra run", () => {
    const off = trade({ what_if: { status: "unavailable", reason: "candles_unavailable", mfe_r: null, mae_r: null, targets: [], after_exit: null, wider_stop: null, ran_further_r: null } });
    expect(whatIfLines(off, 48)[0].text).toMatch(/Candles could not be read/);
    const win = trade({ what_if: { ...trade().what_if!, wider_stop: null, ran_further_r: 2.75 } });
    expect(whatIfLines(win, 48).at(-1)!.text).toBe("price ran +2.75 R further in the next 48 candles");
  });
});

describe("turn into an idea", () => {
  it("round-trips the note through the Ideas prefill", () => {
    const href = ideaFromNoteHref("  Stops were too tight on BTC & ETH.  ", "2026-12-07");
    const params = new URL(href, "https://app.test").searchParams;
    expect(params.get("tab")).toBe("ideas");
    const prefill = prefillFromParams(params)!;
    expect(prefill.text).toBe("Week of 7 Dec: Stops were too tight on BTC & ETH.");
    expect(prefill.family).toBe("all");
  });

  it("keeps the text inside the idea form's limit", () => {
    const params = new URL(ideaFromNoteHref("x".repeat(4000), "2026-12-07"), "https://app.test").searchParams;
    expect(prefillFromParams(params)!.text!.length).toBe(1000);
  });
});
