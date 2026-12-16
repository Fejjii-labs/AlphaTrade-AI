"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { friendlyError } from "@/lib/api/client";
import { type ChartTimeframe, type DayReviewCandle, researchDayReviewApi } from "@/lib/api/research-day-review";
import { type ChartWindow, mergeCandles, nextPage, type PageEdge, TF_MS } from "@/lib/chart-window";

/** Least time between two page reads of one chart (the candle route shares a Binance budget). */
export const MIN_PAGE_GAP_MS = 600;

/**
 * Candles of one coin and timeframe for a first window, plus older / newer pages on demand.
 * Pages join the loaded candles without resetting them; the newer side stops at the last
 * closed candle ("now"); a page that returns nothing ends that side. A new coin, timeframe or
 * window starts over. One read at a time, and not more often than ``MIN_PAGE_GAP_MS``.
 */
export function usePagedCandles(
  symbol: string,
  timeframe: ChartTimeframe,
  window: ChartWindow,
  now: () => number = Date.now,
) {
  const [candles, setCandles] = useState<DayReviewCandle[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<{ left: boolean; right: boolean }>({ left: false, right: false });
  const generation = useRef(0);
  const busy = useRef(false);
  const lastRead = useRef(0);
  const state = useRef<{ candles: DayReviewCandle[]; done: { left: boolean; right: boolean } }>({
    candles: [],
    done: { left: false, right: false },
  });
  const nowRef = useRef(now);
  nowRef.current = now;

  const load = useCallback(async () => {
    const mine = ++generation.current;
    busy.current = false;
    // A new coin, timeframe or window starts over: never draw the old candles under the new key.
    state.current = { candles: [], done: { left: false, right: false } };
    setCandles(null);
    setLoading(true);
    setLoadingMore(false);
    setError(null);
    try {
      const result = await researchDayReviewApi.candles(symbol, timeframe, window.start, window.end);
      if (mine !== generation.current) return;
      state.current = { candles: result.candles, done: { left: false, right: false } };
      lastRead.current = nowRef.current();
      setCandles(result.candles);
      setDone({ left: false, right: false });
    } catch (err) {
      if (mine !== generation.current) return;
      setCandles(null);
      setError(friendlyError(err));
    } finally {
      if (mine === generation.current) setLoading(false);
    }
  }, [symbol, timeframe, window.start, window.end]);

  useEffect(() => {
    void load();
    return () => {
      generation.current += 1;
    };
  }, [load]);

  const loadMore = useCallback(
    async (edge: PageEdge) => {
      const current = state.current;
      if (busy.current || current.done[edge] || current.candles.length === 0) return;
      const at = nowRef.current();
      if (at - lastRead.current < MIN_PAGE_GAP_MS) return;
      const step = TF_MS[timeframe];
      const page = nextPage(
        {
          startMs: current.candles[0].time * 1000,
          endMs: current.candles[current.candles.length - 1].time * 1000 + step,
        },
        edge,
        timeframe,
        at,
      );
      if (!page) {
        current.done = { ...current.done, [edge]: true };
        setDone(current.done);
        return;
      }
      const mine = generation.current;
      busy.current = true;
      lastRead.current = at;
      setLoadingMore(true);
      try {
        const result = await researchDayReviewApi.candles(symbol, timeframe, page.start, page.end);
        if (mine !== generation.current) return;
        if (result.candles.length === 0) {
          current.done = { ...current.done, [edge]: true };
          setDone(current.done);
          return;
        }
        current.candles = mergeCandles(current.candles, result.candles);
        setCandles(current.candles);
      } catch {
        // A failed page keeps what is loaded; the reader can pan again to retry.
      } finally {
        if (mine === generation.current) {
          busy.current = false;
          setLoadingMore(false);
        }
      }
    },
    [symbol, timeframe],
  );

  return { data: candles, loading, loadingMore, error, reload: load, loadMore, done };
}
