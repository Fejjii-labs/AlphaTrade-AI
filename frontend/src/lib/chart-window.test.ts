import { describe, expect, it } from "vitest";

import {
  defaultChartTimeframe,
  initialTradeWindow,
  lastClosedMs,
  MAX_CANDLES,
  mergeCandles,
  nextPage,
  TF_MS,
  tradeWindow,
  visibleRangeText,
} from "./chart-window";

const H = 3_600_000;
const T = Date.parse("2026-12-08T10:00:00Z");
const NOW = Date.parse("2026-12-13T12:00:00Z");
const base = { entryMs: T, exitMs: T + 4 * H, tradeTimeframe: "30m", afterCandles: 48, nowMs: NOW };

describe("tradeWindow", () => {
  it("covers the whole trade with about one trade duration either side, at least the minimum", () => {
    const w = tradeWindow(base, "30m");
    // 4 h trade: before = max(4 h, 30 x 30m = 15 h) = 15 h; after = max(4 h, 48 x 30m = 24 h) = 24 h.
    expect(w.start).toBe(new Date(T - 15 * H).toISOString());
    expect(w.end).toBe(new Date(T + 4 * H + 24 * H).toISOString());
    expect(w.clipped).toBe(false);
  });

  it("pads a long trade by its own duration", () => {
    const w = tradeWindow({ ...base, exitMs: T + 60 * H }, "1h");
    expect(w.start).toBe(new Date(T - 60 * H).toISOString());
    expect(w.end).toBe(new Date(T + 120 * H).toISOString());
  });

  it("starts at the pattern start when it is earlier than the entry", () => {
    const w = tradeWindow({ ...base, patternStartMs: T - 20 * H }, "30m");
    expect(w.start).toBe(new Date(T - 20 * H - 15 * H).toISOString());
  });

  it("ends at now for an open trade, with nothing after it, and never reads past now", () => {
    const open = tradeWindow({ ...base, exitMs: null, nowMs: T + 2 * H }, "30m");
    expect(open.end).toBe(new Date(T + 2 * H).toISOString());
    const recent = tradeWindow({ ...base, exitMs: T + 4 * H, nowMs: T + 10 * H }, "30m");
    expect(Date.parse(recent.end)).toBeLessThanOrEqual(T + 10 * H);
  });

  it("is cut from the left at the 500-candle cap", () => {
    const w = tradeWindow({ ...base, exitMs: T + 400 * H, nowMs: T + 2000 * H }, "15m");
    expect((Date.parse(w.end) - Date.parse(w.start)) / TF_MS["15m"]).toBeLessThanOrEqual(MAX_CANDLES);
    expect(w.clipped).toBe(true);
    expect(Date.parse(w.end)).toBeGreaterThan(T + 400 * H);
  });
});

describe("initialTradeWindow", () => {
  it("uses the trade's own timeframe when the whole window fits", () => {
    const w = initialTradeWindow(base);
    expect(w.timeframe).toBe("30m");
    expect(w.note).toBeNull();
  });

  it("maps a timeframe the chart does not offer to the next longer one", () => {
    expect(defaultChartTimeframe("5m")).toBe("15m");
    expect(defaultChartTimeframe("2h")).toBe("4h");
    expect(defaultChartTimeframe("1d")).toBe("4h");
    expect(defaultChartTimeframe("x")).toBe("15m");
  });

  it("picks the smallest timeframe that fits and says more is available", () => {
    // 8 days: 15m, 30m and 1h all need more than 500 candles with the padding; 4h fits.
    const long = { ...base, tradeTimeframe: "15m", exitMs: T + 8 * 24 * H, nowMs: T + 60 * 24 * H };
    const w = initialTradeWindow(long);
    expect(w.timeframe).toBe("4h");
    expect(w.note).toMatch(/More history is available/);
    expect((Date.parse(w.end) - Date.parse(w.start)) / TF_MS[w.timeframe]).toBeLessThanOrEqual(MAX_CANDLES);
  });

  it("keeps a timeframe the reader picked and cuts the window instead", () => {
    const long = { ...base, tradeTimeframe: "15m", exitMs: T + 8 * 24 * H, nowMs: T + 60 * 24 * H };
    const w = initialTradeWindow(long, "15m");
    expect(w.timeframe).toBe("15m");
    expect(w.note).toMatch(/More history/);
    expect((Date.parse(w.end) - Date.parse(w.start)) / TF_MS["15m"]).toBeLessThanOrEqual(MAX_CANDLES);
  });
});

describe("nextPage", () => {
  const loaded = { startMs: T, endMs: T + 100 * TF_MS["1h"] };

  it("asks for up to 500 older candles on the left", () => {
    const page = nextPage(loaded, "left", "1h", NOW)!;
    expect(page.end).toBe(new Date(T).toISOString());
    expect(Date.parse(page.end) - Date.parse(page.start)).toBe(MAX_CANDLES * TF_MS["1h"]);
  });

  it("asks for newer candles on the right, up to the cap", () => {
    const far = { startMs: T - 1000 * H, endMs: T - 900 * H };
    const page = nextPage(far, "right", "1h", NOW)!;
    expect(page.start).toBe(new Date(T - 900 * H).toISOString());
    expect(Date.parse(page.end) - Date.parse(page.start)).toBe(MAX_CANDLES * TF_MS["1h"]);
  });

  it("stops at the last closed candle: nothing is asked for beyond now", () => {
    const near = { startMs: NOW - 200 * H, endMs: NOW - 10 * H };
    const page = nextPage(near, "right", "1h", NOW)!;
    expect(page.end).toBe(new Date(lastClosedMs(NOW, "1h")).toISOString());
    const atNow = { startMs: NOW - 200 * H, endMs: lastClosedMs(NOW, "1h") };
    expect(nextPage(atNow, "right", "1h", NOW)).toBeNull();
    // Half-way through a 4h candle the open one is not asked for.
    const mid = Date.parse("2026-12-13T13:30:00Z");
    expect(nextPage({ startMs: mid - 50 * H, endMs: Date.parse("2026-12-13T12:00:00Z") }, "right", "4h", mid)).toBeNull();
  });
});

describe("mergeCandles and the range text", () => {
  const c = (time: number, close: number) => ({ time, open: 1, high: 2, low: 0.5, close });

  it("joins pages sorted, one candle per time, the newer read winning", () => {
    expect(mergeCandles([c(300, 1), c(400, 1)], [c(100, 1), c(200, 1), c(300, 9)])).toEqual([c(100, 1), c(200, 1), c(300, 9), c(400, 1)]);
  });

  it("says the visible range in plain words, in UTC", () => {
    const from = Date.parse("2026-12-03T14:00:00Z") / 1000;
    const to = Date.parse("2026-12-09T06:00:00Z") / 1000;
    expect(visibleRangeText(from, to, "1h")).toBe("Showing 3 Dec 14:00 – 9 Dec 06:00 UTC · 1h candles");
  });
});
