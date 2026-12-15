import { apiFetch } from "./client";
import type { ManualDemoAttempt } from "./manual-demo";
import type { CanonicalJournalTradeListItem } from "./types";

export type JournalObservation = {
  id: string;
  category: string;
  observation: string;
  created_at: string;
};
/** One recorded partial exit: a take-profit/stop fill or a stop move. */
export type JournalTradeExitEvent = {
  kind: "fill" | "stop_move" | string;
  fill_kind: "target" | "stop" | "runner_stop" | string | null;
  leg: number | null;
  quantity: string | null;
  price: string | null;
  stop_reason: "breakeven" | "trail" | string | null;
  previous_stop: string | null;
  new_stop: string | null;
  /** "owner_close" / "owner_partial": a fill the owner asked for from Telegram. */
  reason?: "owner_close" | "owner_partial" | string | null;
  occurred_at: string;
};
/** Optional owner-entered "SFP details" on a trade tagged sfp (all fields optional). */
export type JournalSfpDetails = {
  level_type?: "daily_high" | "daily_low" | "weekly_high" | "weekly_low" | "poc" | "vah" | "val" | "vwap" | null;
  level_timeframe?: string | null;
  level_age_days?: string | null;
  level_tests?: number | null;
  htf_bias?: "bullish" | "bearish" | "neutral" | null;
  session?: "asia" | "london" | "new_york" | "other" | null;
  time_tunis?: string | null;
  triggers?: Array<"reclaim_close" | "ltf_bos" | "volume_spike" | "retest">;
  entry_timeframe?: string | null;
  order_type?: "market" | "limit" | "stop" | null;
  stop_reason?: string | null;
  target_reason?: string | null;
  planned_r?: string | null;
  management_notes?: string | null;
  screenshot?: string | null;
};
export type JournalTradeDetail = {
  trade: CanonicalJournalTradeListItem & {
    size: string | null;
    gross_pnl: string | null;
    funding: string | null;
    exit_time: string | null;
    execution_lifecycle_id: string | null;
    notes?: string | null;
    grade?: string | null;
    leverage?: string | null;
    external_ref?: string | null;
    planned_stop_price?: string | null;
    exit_reason?: string | null;
    tags?: string[] | null;
    sfp_details?: JournalSfpDetails | null;
  };
  manual_demo?: ManualDemoAttempt | null;
  evidence: Array<{ id: string; kind: string; caption: string | null; ref: string | null }>;
  rule_checks: Array<{ id: string; rule_key: string; status: string; notes: string | null }>;
  observations: JournalObservation[];
  exit_events?: JournalTradeExitEvent[];
};
export const journalTradeApi = {
  detail: (id: string) => apiFetch<JournalTradeDetail>(`/journal/trades/${encodeURIComponent(id)}`, { auth: true }),
  reflect: (id: string, observation: string) => apiFetch<JournalObservation>(
    `/journal/trades/${encodeURIComponent(id)}/observations`, {
      auth: true,
      method: "POST",
      body: JSON.stringify({ category: "behavioral", observation, emotion_tags: [] }),
    },
  ),
  annotate: (
    id: string,
    body: { strategy_label?: string; grade?: string; notes?: string },
  ) => apiFetch<JournalTradeDetail["trade"]>(
    `/journal/trades/${encodeURIComponent(id)}/annotation`,
    { auth: true, method: "PATCH", body: JSON.stringify(body) },
  ),
  setSfpDetails: (id: string, body: JournalSfpDetails) => apiFetch<JournalTradeDetail["trade"]>(
    `/journal/trades/${encodeURIComponent(id)}/sfp-details`,
    { auth: true, method: "PUT", body: JSON.stringify(body) },
  ),
};
