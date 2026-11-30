import { apiFetch } from "./client";

/** Outcomes in R; average and win rate stay null below the minimum sample. */
export type RStat = { count: number; enough: boolean; average_r: number | null; win_rate: number | null };
export type CodeCount = { code: string; label: string; count: number };

/** Read-only profile computed from recorded SFP calls, Journal trades and lessons. */
export type TradingProfile = {
  generated_at: string;
  min_sample: number;
  sfp: {
    alerted: number;
    taken: number;
    skipped: number;
    unanswered: number;
    /** Rated setups whose outcome is a real demo trade (otherwise simulated). */
    real_outcomes: number;
    notes: number;
    taken_outcome: RStat;
    skipped_outcome: RStat;
  };
  hand: { closed: number; decided: number; win_rate: number | null; outcome: RStat };
  bot_reviewed: number;
  bot_review_codes: CodeCount[];
  accepted_lessons: number;
  lessons: string[];
  lines: string[];
};

export const tradingProfileApi = {
  get: () => apiFetch<TradingProfile>("/agent/trading-profile", { auth: true }),
};
