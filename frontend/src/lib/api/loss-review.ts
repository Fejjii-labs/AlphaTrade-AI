import { apiFetch } from "./client";

/** Counts over a group of losing and break-even bot trades; `*_known` is the denominator. */
export type LossReviewTally = {
  n: number;
  net_r: number;
  half_r_known: number;
  half_r_reached: number;
  half_r_positive: number;
  swing_known: number;
  swing_reached: number;
  swing_positive: number;
  original_stop_known: number;
  original_stop_positive: number;
  trend_known: number;
  against_trend: number;
};
export type LossReviewGroup = { name: string; tally: LossReviewTally };
export type LossReviewTrade = {
  exit_time: string;
  coin: string;
  direction: string;
  strategy_family: string;
  timeframe: string;
  outcome: "loss" | "breakeven";
  net_r: number;
  best_r: number | null;
  reached_half_r: boolean | null;
  trend: "with" | "against" | "unknown";
  vol_percentile: number | null;
  swing_what_if_positive: boolean | null;
  half_r_what_if_positive: boolean | null;
  original_stop_what_if_positive: boolean | null;
  sentence: string;
};
/** GET /journal/loss-review: one week (Monday to Sunday, UTC), computed in code, read-only. */
export type LossReview = {
  available: boolean;
  week_start: string;
  week_end: string;
  headline: string;
  overall: LossReviewTally;
  by_strategy: LossReviewGroup[];
  by_timeframe: LossReviewGroup[];
  by_coin: LossReviewGroup[];
  trades: LossReviewTrade[];
};

export const lossReviewApi = {
  get: (weekStart?: string) =>
    apiFetch<LossReview>("/journal/loss-review", {
      auth: true,
      query: weekStart ? { week_start: weekStart } : undefined,
    }),
};
