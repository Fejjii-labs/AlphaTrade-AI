import type { ChartTimeframe, DayReviewCandle } from "@/lib/api/research-day-review";

/** Chart timeframes the candles route serves, shortest first, and the route's per-request cap. */
export const CHART_TIMEFRAMES: readonly ChartTimeframe[] = ["5m", "15m", "30m", "1h", "4h", "1d"];
export const TF_MS: Record<ChartTimeframe, number> = {
  "5m": 300_000,
  "15m": 900_000,
  "30m": 1_800_000,
  "1h": 3_600_000,
  "4h": 14_400_000,
  "1d": 86_400_000,
};
export const MAX_CANDLES = 500;
/** Candles of the chosen timeframe kept before a trade, at least. */
export const MIN_BEFORE_CANDLES = 30;

export type ChartWindow = { start: string; end: string };

export type TradeWindowInput = {
  /** Entry time (ms). */
  entryMs: number;
  /** Pattern start (ms) when known; the window starts at the earlier of this and the entry. */
  patternStartMs?: number | null;
  /** Exit time (ms), or null while the trade is open (then the window ends at ``nowMs``). */
  exitMs: number | null;
  /** The trade's own trigger timeframe, e.g. "30m", "2h". */
  tradeTimeframe: string;
  /** Candles of the trade's timeframe the "what if" numbers look past the exit. */
  afterCandles: number;
  nowMs: number;
};

export type TradeWindow = ChartWindow & {
  timeframe: ChartTimeframe;
  /** More candles exist than fit the first window (zoom out or pan to load them). */
  note: string | null;
};

const MORE_NOTE = "More history is available: zoom out or drag the chart sideways to load it.";

function minutesOf(tf: string): number | null {
  const m = /^(\d+)([mhd])$/.exec(tf);
  if (!m) return null;
  return Number(m[1]) * (m[2] === "m" ? 1 : m[2] === "h" ? 60 : 1440);
}

/** The listed timeframe a trade's own timeframe maps to: itself, else the next longer one. */
export function defaultChartTimeframe(tradeTimeframe: string): ChartTimeframe {
  const minutes = minutesOf(tradeTimeframe);
  if (minutes == null) return "15m";
  return CHART_TIMEFRAMES.find((tf) => TF_MS[tf] >= minutes * 60_000) ?? "4h";
}

/** Start of the last closed candle boundary at ``nowMs``. */
export function lastClosedMs(nowMs: number, tf: ChartTimeframe): number {
  return Math.floor(nowMs / TF_MS[tf]) * TF_MS[tf];
}

/**
 * The window of the whole trade plus context, on ``timeframe``.
 *
 * Starts at the earlier of the pattern start and the entry, minus about one trade duration (at
 * least 30 candles); ends at the exit (now while open) plus about one trade duration (at least
 * the "what if" candles), never later than now. When that holds more than 500 candles the padding
 * shrinks to fit, so the trade stays in view.
 */
export function tradeWindow(input: TradeWindowInput, timeframe: ChartTimeframe): ChartWindow & { clipped: boolean } {
  const step = TF_MS[timeframe];
  const tradeMinutes = minutesOf(input.tradeTimeframe) ?? step / 60_000;
  const open = input.exitMs == null;
  const endOfTrade = Math.min(input.exitMs ?? input.nowMs, input.nowMs);
  const duration = Math.max(endOfTrade - input.entryMs, 0);
  const first = Math.min(input.patternStartMs ?? input.entryMs, input.entryMs);
  const before = Math.max(duration, MIN_BEFORE_CANDLES * step);
  const after = open ? 0 : Math.max(duration, input.afterCandles * tradeMinutes * 60_000);
  // Over the cap: shrink the padding first (the trade itself always stays in view); only a trade
  // longer than the cap on its own is cut, from the left.
  const budget = MAX_CANDLES * step;
  const span = Math.max(endOfTrade - first, 0);
  let padBefore = before;
  let padAfter = after;
  let clipped = false;
  if (span + before + after > budget) {
    clipped = true;
    const room = Math.max(budget - span, 0);
    padBefore = Math.min(before, room / 2);
    padAfter = Math.min(after, room - padBefore);
  }
  const end = Math.min(Math.ceil((endOfTrade + padAfter) / step) * step, lastClosedMs(input.nowMs, timeframe));
  let start = Math.floor((first - padBefore) / step) * step;
  if (end - start > budget) start = end - budget;
  return { start: new Date(start).toISOString(), end: new Date(end).toISOString(), clipped };
}

/**
 * The first window of a trade chart. The default timeframe is the trade's own; when the whole
 * window would pass the 500-candle cap the smallest timeframe that fits is used instead (and the
 * note says more is available). ``preferred`` is a timeframe the reader picked; it is kept and
 * the window is cut to the cap instead.
 */
export function initialTradeWindow(input: TradeWindowInput, preferred?: ChartTimeframe): TradeWindow {
  if (preferred) {
    const w = tradeWindow(input, preferred);
    return { start: w.start, end: w.end, timeframe: preferred, note: w.clipped ? MORE_NOTE : null };
  }
  const own = defaultChartTimeframe(input.tradeTimeframe);
  const fits = CHART_TIMEFRAMES.filter((tf) => TF_MS[tf] >= TF_MS[own]).find((tf) => !tradeWindow(input, tf).clipped);
  const timeframe = fits ?? "4h";
  const w = tradeWindow(input, timeframe);
  return { start: w.start, end: w.end, timeframe, note: fits === own ? null : MORE_NOTE };
}

export type PageEdge = "left" | "right";

/**
 * The next page to fetch past the loaded candles: up to 500 candles older (left) or newer
 * (right). The right edge stops at the last closed candle, so nothing is asked for beyond now.
 * Returns null when there is nothing more to load on that side.
 */
export function nextPage(
  loaded: { startMs: number; endMs: number },
  edge: PageEdge,
  timeframe: ChartTimeframe,
  nowMs: number,
): ChartWindow | null {
  const step = TF_MS[timeframe];
  if (edge === "left") {
    const end = loaded.startMs;
    return { start: new Date(end - MAX_CANDLES * step).toISOString(), end: new Date(end).toISOString() };
  }
  const limit = lastClosedMs(nowMs, timeframe);
  const start = loaded.endMs;
  if (start >= limit) return null;
  const end = Math.min(start + MAX_CANDLES * step, limit);
  return { start: new Date(start).toISOString(), end: new Date(end).toISOString() };
}

/** Candles of two pages joined: sorted by time, one per time (the newer read wins). */
export function mergeCandles(existing: readonly DayReviewCandle[], incoming: readonly DayReviewCandle[]): DayReviewCandle[] {
  const byTime = new Map<number, DayReviewCandle>();
  for (const c of existing) byTime.set(c.time, c);
  for (const c of incoming) byTime.set(c.time, c);
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

/** "Showing 3 Dec 14:00 – 9 Dec 06:00 UTC · 1h candles" for the candles on screen. */
export function visibleRangeText(fromSec: number, toSec: number, timeframe: string): string {
  const fmt = (sec: number) => {
    const d = new Date(sec * 1000);
    const month = d.toLocaleString("en-GB", { month: "short", timeZone: "UTC" });
    return `${d.getUTCDate()} ${month} ${d.toISOString().slice(11, 16)}`;
  };
  return `Showing ${fmt(fromSec)} – ${fmt(toSec)} UTC · ${timeframe} candles`;
}
