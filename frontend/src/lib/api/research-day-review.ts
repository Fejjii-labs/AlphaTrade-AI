import { apiFetch } from "./client";

/** Research -> Day review (backend `app/schemas/day_review.py`). Prices are decimal strings. */
export type DayReviewOutcome = "traded" | "turned_down" | "never_confirmed";
export type DayReviewFamily = "nested" | "sfp" | "d_line";
export type DayReviewVerdict = "good_call" | "bot_wrong";
export type ChartTimeframe = "5m" | "15m" | "30m" | "1h" | "4h" | "1d";

export type DayReviewLadder = {
  ladder_families: string[];
  tp1_r: string;
  nested_targets: string;
  breakeven: boolean;
  runner_lookback_bars: number;
};

export type DayReviewSummary = {
  setups: number;
  reached_final_check: number;
  traded: number;
  turned_down: number;
  never_confirmed: number;
  all_eligible_simulated: number;
  all_eligible_r: number;
  all_eligible_open: number;
  coins: string[];
  /** The day held more setup records than the review reads; only the earliest are shown. */
  truncated?: boolean;
  setup_row_limit?: number | null;
};

export type DayReviewMarker = { kind: string; time: string; price: string | null };
export type DayReviewTarget = { label: string; price: string; fraction: string };
export type DayReviewSimEvent = { kind: string; time: string; price: string; fraction: string };

export type DayReviewSim = {
  status: "closed" | "open" | "not_simulated";
  reason: string | null;
  entry: string | null;
  entry_time: string | null;
  stop: string | null;
  targets: DayReviewTarget[];
  runner_fraction: string | null;
  ladder_rule: string | null;
  r: number | null;
  exit_time: string | null;
  last_price: string | null;
  events: DayReviewSimEvent[];
};

export type DayReviewFeedback = { verdict: DayReviewVerdict; note: string | null; updated_at: string };

export type DayReviewSetup = {
  key: string;
  symbol: string;
  timeframe: string;
  direction: string;
  family: DayReviewFamily;
  stage: string;
  observed_at: string;
  state: string;
  outcome: DayReviewOutcome;
  reached_final_check: boolean;
  skip_reason: string | null;
  gate: string | null;
  duplicates: number;
  plan: { confirmed_at: string; entry: string | null; stop: string; targets: string[] } | null;
  markers: DayReviewMarker[];
  real: { status: "open" | "closed"; r: number | null } | null;
  sim: DayReviewSim | null;
  feedback: DayReviewFeedback | null;
};

export type DayReviewGate = {
  gate: string;
  label: string;
  refused: number;
  simulated: number;
  wins: number;
  losses: number;
  open: number;
  total_r: number;
  setup_keys: string[];
};

export type DayReview = {
  available: boolean;
  sample: boolean;
  day: string;
  computed_at: string | null;
  final: boolean;
  sim_version: string | null;
  candle_source: string | null;
  ladder: DayReviewLadder | null;
  summary: DayReviewSummary | null;
  setups: DayReviewSetup[];
  what_if: DayReviewGate[];
};

export type DayReviewCandle = { time: number; open: number; high: number; low: number; close: number };
export type DayReviewCandles = {
  symbol: string;
  timeframe: ChartTimeframe;
  source: string;
  sample: boolean;
  candles: DayReviewCandle[];
};

export const researchDayReviewApi = {
  get: (day: string) => apiFetch<DayReview>("/research/day-review", { auth: true, query: { day } }),
  candles: (symbol: string, timeframe: ChartTimeframe, start: string, end: string) =>
    apiFetch<DayReviewCandles>("/research/day-review/candles", {
      auth: true,
      query: { symbol, timeframe, start, end },
    }),
  saveFeedback: (setupKey: string, body: { day: string; verdict: DayReviewVerdict; note: string | null }) =>
    apiFetch<DayReviewFeedback>(`/research/day-review/feedback/${encodeURIComponent(setupKey)}`, {
      auth: true,
      method: "PUT",
      body: JSON.stringify(body),
    }),
  clearFeedback: (setupKey: string) =>
    apiFetch<void>(`/research/day-review/feedback/${encodeURIComponent(setupKey)}`, {
      auth: true,
      method: "DELETE",
    }),
};
