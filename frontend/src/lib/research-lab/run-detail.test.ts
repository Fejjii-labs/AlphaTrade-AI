import { afterEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_SORT,
  defaultTimeframe,
  fillLabels,
  formatTradeR,
  loadRunDetail,
  MAX_WINDOW_CANDLES,
  type RunTrade,
  sideLines,
  sideMarkers,
  skipReasonText,
  sortTrades,
  tradeTitle,
  tradeWindow,
} from "./run-detail";

const ENTRY = 1_717_236_000; // 2024-06-01 10:00 UTC

function trade(over: Partial<RunTrade> = {}): RunTrade {
  return {
    id: "nested-BTCUSDT-15m-1-long",
    symbol: "BTCUSDT",
    tf: "15m",
    family: "nested",
    direction: "long",
    period: "2023-11..2024-10",
    entryTime: ENTRY,
    entry: 100,
    stop: 98,
    delta: 1.5,
    base: { taken: true, r: -1.05, targets: [[101.5, 0.15], [104, 0.5]], fills: [[ENTRY + 3600, 1, 98, "stop"]], exitTime: ENTRY + 3600 },
    cand: {
      taken: true,
      r: 0.45,
      targets: [[102, 0.5]],
      fills: [
        [ENTRY + 1800, 0.5, 102, "target"],
        [ENTRY + 7200, 0.25, 103.3, "other"],
        [ENTRY + 9000, 0.25, 100.1, "stop"],
      ],
      exitTime: ENTRY + 9000,
    },
    ...over,
  };
}

describe("run detail helpers", () => {
  it("formats single-trade R with two decimals", () => {
    expect(formatTradeR(1.254)).toBe("+1.25R");
    expect(formatTradeR(-0.4)).toBe("-0.40R");
    expect(formatTradeR(0.001)).toBe("0.00R");
    expect(tradeTitle(trade())).toBe("BTC long · Nested · 15m");
    expect(skipReasonText("filter_trend_4h")).toBe("against the 4h trend");
    expect(skipReasonText("some_new_rule")).toBe("some new rule");
  });

  it("sorts by size of change by default and by any column, keeping ties stable", () => {
    const a = trade({ id: "a", symbol: "ZECUSDT", delta: -0.5, entryTime: 3, base: { taken: false, r: 2, reason: null } });
    const b = trade({ id: "b", symbol: "BTCUSDT", delta: -2, entryTime: 1, base: { taken: false, r: 1, reason: null } });
    const c = trade({ id: "c", symbol: "ETHUSDT", delta: -2, entryTime: 2, base: { taken: false, r: 3, reason: null } });
    const ids = (key: Parameters<typeof sortTrades>[1]) => sortTrades([a, b, c], key).map((t) => t.id);
    expect(ids(DEFAULT_SORT)).toEqual(["b", "c", "a"]);
    expect(ids({ key: "base", descending: true })).toEqual(["c", "a", "b"]);
    expect(ids({ key: "time", descending: false })).toEqual(["b", "c", "a"]);
    expect(ids({ key: "coin", descending: false })).toEqual(["b", "c", "a"]);
    expect(ids({ key: "coin", descending: true })).toEqual(["a", "c", "b"]);
  });

  it("keeps every candle window under the route's limit and aligned to the timeframe", () => {
    const short = trade();
    expect(defaultTimeframe(short)).toBe("15m");
    const w = tradeWindow(short, "15m");
    expect(w.clipped).toBe(false);
    expect(Date.parse(w.start) / 1000).toBe(ENTRY - 40 * 900);
    expect(w.endSeconds).toBe(ENTRY + 9000 + 900 + 20 * 900);
    // A trade that runs 30 days does not fit 15m or 1h: default to 4h; a short chart is clipped.
    const long = trade({ cand: { taken: true, r: 3, targets: [], fills: [], exitTime: ENTRY + 30 * 86_400 } });
    expect(defaultTimeframe(long)).toBe("4h");
    for (const tf of ["15m", "30m", "1h", "4h"] as const) {
      const win = tradeWindow(long, tf);
      const step = { "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400 }[tf];
      const candles = (win.endSeconds - Date.parse(win.start) / 1000) / step;
      expect(candles).toBeLessThanOrEqual(MAX_WINDOW_CANDLES);
      expect(Number.isInteger(candles)).toBe(true);
      expect(win.clipped).toBe(tf !== "4h");
      expect((win.endSeconds - Date.parse(win.start) / 1000) / 86_400).toBeLessThanOrEqual(83.4);
    }
    // A 1h trade never defaults to a shorter chart than its own.
    expect(defaultTimeframe(trade({ tf: "1h" }))).toBe("1h");
  });

  it("builds entry, stop, target lines and exit markers for one version", () => {
    const t = trade();
    expect(sideLines(t, t.base).map((l) => `${l.title}@${l.price}`)).toEqual(["Entry@100", "Stop@98", "TP1@101.5", "TP2@104"]);
    expect(fillLabels(t.cand)).toEqual(["TP1", "Exit", "Stop"]);
    const markers = sideMarkers(t, t.cand, "1h", ENTRY + 8000);
    expect(markers.map((m) => m.text)).toEqual(["Entry", "TP1", "Exit"]); // the last fill is past the window
    expect(markers[0]).toMatchObject({ time: ENTRY, shape: "arrowUp", position: "belowBar" });
    expect(markers[1]).toMatchObject({ time: ENTRY, colorToken: "--color-positive", shape: "circle" });
    const skipped = { taken: false, r: 0, reason: "filter_hour" } as const;
    expect(sideLines(t, skipped).map((l) => l.title)).toEqual(["Entry", "Stop"]);
    expect(sideMarkers({ ...t, direction: "short" }, skipped, "15m", ENTRY + 1)).toEqual([
      expect.objectContaining({ text: "Signal", shape: "arrowDown", position: "aboveBar" }),
    ]);
  });
});

describe("loadRunDetail", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("fetches only well-formed file names from the static folder", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ version: 1, breakdowns: { coin: [], period: [], timeframe: [] }, lists: null })));
    vi.stubGlobal("fetch", fetchMock);
    await expect(loadRunDetail("../secret.json")).rejects.toThrow("no detail file");
    expect(fetchMock).not.toHaveBeenCalled();
    await expect(loadRunDetail("05caadabdea9_dev.json")).resolves.toMatchObject({ version: 1, lists: null });
    expect(fetchMock).toHaveBeenLastCalledWith("/research-lab/runs/05caadabdea9_dev.json");
    await loadRunDetail("05caadabdea9_dev.json", "2026-12-03T01:02:40Z");
    expect(fetchMock).toHaveBeenLastCalledWith("/research-lab/runs/05caadabdea9_dev.json?v=2026-12-03T01%3A02%3A40Z");
  });

  it("turns a missing file, a network failure and an unknown format into plain errors", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("nope", { status: 404 })));
    await expect(loadRunDetail("05caadabdea9_dev.json")).rejects.toThrow("could not be loaded");
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("offline"))));
    await expect(loadRunDetail("05caadabdea9_dev.json")).rejects.toThrow("Check your connection");
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ version: 2 }))));
    await expect(loadRunDetail("05caadabdea9_dev.json")).rejects.toThrow("format");
  });
});
