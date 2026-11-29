import type { JournalStatsBucket } from "./api/types";
import { stripDisplayIdentifiers } from "./format";

export const STRATEGY_FAMILIES = ["D-line", "Nested", "SFP", "Other"] as const;
export type StrategyFamily = (typeof STRATEGY_FAMILIES)[number];

export interface ParsedStrategy {
  family: StrategyFamily;
  coin: string | null;
  direction: "Long" | "Short" | null;
  timeframe: string | null;
  /** Readable name, e.g. "D-line · BTC short · 30m"; never an id or hash. */
  name: string;
}

const FAMILIES: Record<string, StrategyFamily> = { "d-line": "D-line", dline: "D-line", nested: "Nested", sfp: "SFP" };

/** "BTCUSDT" / "BTC-USDT" / "btc" → "BTC". */
export function coinOf(symbol: string): string {
  const compact = symbol.toUpperCase().replace(/[-_/]/g, "").replace(/SWAP$/, "");
  const coin = compact.replace(/(USDT|USDC|USD)$/, "");
  return coin || compact;
}

/**
 * Family, coin, direction and timeframe from a strategy label. Reads both
 * "D-line · BTC short · 30m (2)" and older "D-line BTCUSDT short 30m c0b13a09802b".
 * The first word is the family; anything that is not D-line, Nested or SFP is Other.
 */
export function parseStrategyLabel(label: string): ParsedStrategy {
  const variant = /\s*\((\d+)\)\s*$/.exec(label);
  const base = stripDisplayIdentifiers(variant ? label.slice(0, variant.index) : label);
  const tokens = base.replace(/·/g, " ").split(/\s+/).filter(Boolean);
  const family = FAMILIES[(tokens[0] ?? "").toLowerCase()] ?? "Other";
  const sideAt = tokens.findIndex((t) => /^(long|short)$/i.test(t));
  const direction = sideAt < 0 ? null : tokens[sideAt]!.toLowerCase() === "long" ? "Long" : "Short";
  const coin = sideAt > 0 && (family === "Other" || sideAt > 1) ? coinOf(tokens[sideAt - 1]!) : null;
  const timeframe = tokens.find((t) => /^\d+[mhdw]$/i.test(t)) ?? null;
  const name =
    family !== "Other" && coin && direction && timeframe
      ? `${family} · ${coin} ${direction.toLowerCase()} · ${timeframe}${variant ? ` (${variant[1]})` : ""}`
      : stripDisplayIdentifiers(label) || "Unnamed strategy";
  return { family, coin, direction, timeframe, name };
}

export interface BucketTotals {
  trades: number;
  winRate: number | null;
  net: number | null;
}

/** Group totals: trades and net P&L add up; win % is wins ÷ (wins + losses) over the group. */
export function totalsOf(buckets: JournalStatsBucket[]): BucketTotals {
  let trades = 0, wins = 0, decided = 0, net: number | null = null;
  for (const { metrics: m } of buckets) {
    trades += m.trade_count;
    wins += m.wins;
    decided += m.wins + m.losses;
    const pnl = m.net_pnl_total == null ? NaN : Number(m.net_pnl_total);
    if (Number.isFinite(pnl)) net = (net ?? 0) + pnl;
  }
  return { trades, winRate: decided ? wins / decided : null, net };
}

export type StatsSort = "net" | "trades" | "win";
export const STATS_SORTS: Record<StatsSort, string> = { net: "Net P&L", trades: "Trades", win: "Win %" };

function sortValue(bucket: JournalStatsBucket, sort: StatsSort): number | null {
  const m = bucket.metrics;
  if (sort === "trades") return m.trade_count;
  if (sort === "win") return m.win_rate;
  const net = m.net_pnl_total == null ? NaN : Number(m.net_pnl_total);
  return Number.isFinite(net) ? net : null;
}

/** Highest first; rows without a value go last. */
export function sortBuckets<T extends JournalStatsBucket>(buckets: T[], sort: StatsSort): T[] {
  return [...buckets].sort((a, b) => {
    const x = sortValue(a, sort), y = sortValue(b, sort);
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;
    return y - x;
  });
}
