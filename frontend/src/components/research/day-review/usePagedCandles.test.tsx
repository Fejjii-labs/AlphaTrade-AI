import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { researchDayReviewApi } from "@/lib/api/research-day-review";
import { MAX_CANDLES } from "@/lib/chart-window";

import { MIN_PAGE_GAP_MS, usePagedCandles } from "./usePagedCandles";

const H = 3600;
const NOW = Date.parse("2026-12-13T12:00:00Z");
const WINDOW = { start: "2026-12-08T00:00:00.000Z", end: "2026-12-09T00:00:00.000Z" };
const t0 = Date.parse(WINDOW.start) / 1000;
const bars = (from: number, count: number) =>
  Array.from({ length: count }, (_, i) => ({ time: from + i * H, open: 1, high: 2, low: 0.5, close: 1.5 }));
const reply = (candles: ReturnType<typeof bars>) => ({ symbol: "BTCUSDT", timeframe: "1h" as const, source: "x", sample: false, candles });

let clock = NOW;
let spy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  clock = NOW;
  spy = vi.spyOn(researchDayReviewApi, "candles").mockImplementation(async (_s, _t, start) => {
    const from = Date.parse(start) / 1000;
    return reply(bars(from, 24));
  });
});
afterEach(() => vi.restoreAllMocks());

function setup() {
  return renderHook(() => usePagedCandles("BTCUSDT", "1h", WINDOW, () => clock));
}

describe("usePagedCandles", () => {
  it("drops the old candles when the timeframe changes, so a new view never shows them", async () => {
    const { result, rerender } = renderHook(({ tf }: { tf: "1h" | "1d" }) => usePagedCandles("BTCUSDT", tf, WINDOW, () => clock), {
      initialProps: { tf: "1h" },
    });
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    let release: () => void = () => {};
    spy.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve(reply(bars(t0, 5))); }));
    rerender({ tf: "1d" });
    await waitFor(() => expect(result.current.data).toBeNull());
    await act(async () => release());
    await waitFor(() => expect(result.current.data).toHaveLength(5));
  });

  it("loads the first window, then prepends an older page without dropping what is loaded", async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    clock += MIN_PAGE_GAP_MS + 1;
    await act(async () => result.current.loadMore("left"));
    expect(spy).toHaveBeenLastCalledWith("BTCUSDT", "1h", new Date((t0 - MAX_CANDLES * H) * 1000).toISOString(), WINDOW.start);
    expect(result.current.data).toHaveLength(48);
    expect(result.current.data![0].time).toBe(t0 - MAX_CANDLES * H);
    expect(result.current.data!.map((c) => c.time)).toEqual([...result.current.data!.map((c) => c.time)].sort((a, b) => a - b));
  });

  it("appends newer candles on the right and asks at most 500 per request", async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    clock += MIN_PAGE_GAP_MS + 1;
    await act(async () => result.current.loadMore("right"));
    const [, , start, end] = spy.mock.calls.at(-1)!;
    expect(Date.parse(end) - Date.parse(start)).toBeLessThanOrEqual(MAX_CANDLES * H * 1000);
    expect(start).toBe(new Date((t0 + 24 * H) * 1000).toISOString());
    expect(result.current.data).toHaveLength(48);
  });

  it("never asks beyond now: at the last closed candle the right side is done and nothing is read", async () => {
    spy.mockImplementation(async () => reply(bars(Math.floor(NOW / 1000 / H) * H - 24 * H, 24)));
    const { result } = setup();
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    clock += MIN_PAGE_GAP_MS + 1;
    const reads = spy.mock.calls.length;
    await act(async () => result.current.loadMore("right"));
    expect(spy.mock.calls.length).toBe(reads);
    expect(result.current.done.right).toBe(true);
  });

  it("reads one page at a time and not more often than the minimum gap", async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    const reads = spy.mock.calls.length;
    await act(async () => result.current.loadMore("left")); // too soon after the first read
    expect(spy.mock.calls.length).toBe(reads);
    clock += MIN_PAGE_GAP_MS + 1;
    let release: () => void = () => {};
    spy.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve(reply(bars(t0 - 24 * H, 24))); }));
    await act(async () => {
      void result.current.loadMore("left");
      void result.current.loadMore("left"); // in flight: ignored
    });
    expect(spy.mock.calls.length).toBe(reads + 1);
    await act(async () => release());
    await waitFor(() => expect(result.current.data).toHaveLength(48));
  });

  it("ends a side when a page comes back empty", async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    spy.mockResolvedValueOnce(reply([]));
    clock += MIN_PAGE_GAP_MS + 1;
    await act(async () => result.current.loadMore("left"));
    expect(result.current.done.left).toBe(true);
    const reads = spy.mock.calls.length;
    clock += MIN_PAGE_GAP_MS + 1;
    await act(async () => result.current.loadMore("left"));
    expect(spy.mock.calls.length).toBe(reads);
  });

  it("keeps the loaded candles when a page fails", async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.data).toHaveLength(24));
    spy.mockRejectedValueOnce(new Error("busy"));
    clock += MIN_PAGE_GAP_MS + 1;
    await act(async () => result.current.loadMore("left"));
    expect(result.current.data).toHaveLength(24);
    expect(result.current.error).toBeNull();
  });
});
