import { apiFetch } from "./client";

/** Research -> Week review (backend `app/schemas/week_review.py`). Prices are decimal strings. */
export type WeekTradeKind = "bot" | "hand";
export type WeekReached = "during" | "after_exit" | "not_reached";

export type WeekTarget = { label: string; price: string };
export type WeekFill = { kind: string; time: string; price: string };

export type WeekWhatIfTarget = {
  label: string;
  price: string;
  r: number;
  reached: WeekReached;
  reached_at: string | null;
};

export type WeekAfterExit = { candles: number; complete: boolean; best_r: number | null; worst_r: number | null };

export type WeekWiderStop = {
  status: "found" | "closed_before_stop" | "no_target" | "tp1_reached_before_exit" | "tp1_not_reached";
  stop_r: number | null;
  stop_price: string | null;
  tp1_r_at_wider_stop: number | null;
  tp1_r_at_planned_stop: number | null;
};

export type WeekWhatIf = {
  status: "ok" | "unavailable";
  reason: string | null;
  mfe_r: number | null;
  mae_r: number | null;
  targets: WeekWhatIfTarget[];
  after_exit: WeekAfterExit | null;
  wider_stop: WeekWiderStop | null;
  ran_further_r: number | null;
};

export type WeekTrade = {
  key: string;
  kind: WeekTradeKind;
  symbol: string;
  direction: "long" | "short";
  strategy: string;
  timeframe: string;
  status: "open" | "closed";
  entry_time: string;
  entry_price: string;
  stop: string | null;
  targets: WeekTarget[];
  exit_time: string | null;
  exit_price: string | null;
  exit_reason: string | null;
  r: number | null;
  net_pnl: string | null;
  fills: WeekFill[];
  what_if: WeekWhatIf | null;
};

export type WeekBucket = { trades: number; wins: number; losses: number; open: number; total_r: number; net_pnl: string | null };
export type WeekGroup = WeekBucket & { name: string };
export type WeekSummary = WeekBucket & {
  analysed: number;
  avg_mfe_r: number | null;
  avg_mae_r: number | null;
  losers_analysed: number;
  losers_never_in_profit: number;
  losers_in_profit_then_reversed: number;
  by_strategy: WeekGroup[];
  by_coin: WeekGroup[];
};

export type WeekNote = { text: string; updated_at: string | null };

export type WeekReview = {
  available: boolean;
  sample: boolean;
  week_start: string;
  week_end: string;
  include_hand: boolean;
  computed_at: string | null;
  candle_source: string | null;
  after_exit_candles: number;
  sim_version: string | null;
  trades: WeekTrade[];
  summary: WeekSummary | null;
  candle_limit_skipped: number;
  truncated: boolean;
  note: WeekNote;
};

export const researchWeekReviewApi = {
  get: (weekStart: string, includeHand: boolean) =>
    apiFetch<WeekReview>("/research/week-review", {
      auth: true,
      query: { week_start: weekStart, include_hand: includeHand },
    }),
  saveNote: (weekStart: string, text: string) =>
    apiFetch<WeekNote>("/research/week-review/note", {
      auth: true,
      method: "PUT",
      body: JSON.stringify({ week_start: weekStart, text }),
    }),
};
