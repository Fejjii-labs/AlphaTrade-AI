import { apiFetch } from "./client";

/** Current price with its source and freshness. `stale`: no P&L is computed from it. */
export interface OpenPositionPrice {
  value: string | null;
  source: "market_feed" | "blofin_demo_mark" | "sample" | null;
  as_of: string | null;
  stale: boolean;
}

export interface OpenPositionTarget {
  /** "TP1", "TP2", ... or "Runner". */
  label: string;
  /** Null for a trailing runner. */
  price: string | null;
  size_percent: string | null;
  status: "open" | "partial" | "filled";
  pnl_if_hit: string | null;
  realized_pnl: string | null;
}

export interface OpenPosition {
  trade_id: string;
  symbol: string;
  direction: "long" | "short";
  /** "Nested", "D-line", "SFP", ... or "Manual". */
  strategy: string;
  kind: "bot" | "manual";
  opened_at: string | null;
  entry_price: string;
  quantity: string | null;
  price: OpenPositionPrice;
  unrealized_pnl: string | null;
  unrealized_pnl_percent: string | null;
  unrealized_r: string | null;
  realized_pnl: string | null;
  stop_price: string | null;
  stop_moved: boolean;
  stop_distance_percent: string | null;
  risk_from_here: string | null;
  targets: OpenPositionTarget[];
  /** The Bot page offers "Close now" for this trade. */
  can_close: boolean;
}

/** GET /dashboard/open-positions. `sample`: a guest demo's made-up positions. */
export interface DashboardOpenPositions {
  sample: boolean;
  generated_at: string;
  items: OpenPosition[];
}

export const openPositionsApi = {
  latest: (signal?: AbortSignal) =>
    apiFetch<DashboardOpenPositions>("/dashboard/open-positions", { auth: true, signal }),
};
