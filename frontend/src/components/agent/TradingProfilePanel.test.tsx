import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { TradingProfilePanel } from "./TradingProfilePanel";

const get = vi.fn();
vi.mock("@/lib/api/trading-profile", () => ({ tradingProfileApi: { get: () => get() } }));

afterEach(() => { cleanup(); get.mockReset(); });

const stat = { count: 3, enough: false, average_r: null, win_rate: null };

it("shows the profile lines grouped, with the sample-size note", async () => {
  get.mockResolvedValue({
    generated_at: "2026-11-28T10:00:00Z",
    min_sample: 10,
    sfp: { alerted: 3, taken: 1, skipped: 2, unanswered: 0, notes: 0, taken_outcome: stat, skipped_outcome: stat },
    hand: { closed: 0, decided: 0, win_rate: null, outcome: { ...stat, count: 0 } },
    bot_reviewed: 0,
    bot_review_codes: [],
    accepted_lessons: 1,
    lessons: ["Keep the no-volume rule."],
    lines: [
      "SFP spotter: 3 setups alerted; you took 1, skipped 2, left 0 unanswered; 0 with a note.",
      "Skipped for 'No volume' (2×): 2 with an outcome, too few to judge (need 10).",
      "Hand trades: no closed hand trades in the Journal.",
      "Accepted lessons: 1.",
    ],
  });
  render(<TradingProfilePanel />);
  expect(await screen.findByTestId("trading-profile")).toBeInTheDocument();
  expect(screen.getByText(/below 10 it says too few to judge/)).toBeInTheDocument();
  expect(screen.getByText(/Skipped for 'No volume'/)).toBeInTheDocument();
  expect(screen.getByText("Hand trades: no closed hand trades in the Journal.")).toBeInTheDocument();
  expect(screen.getByText("Keep the no-volume rule.")).toBeInTheDocument();
});

it("says when the profile cannot be read", async () => {
  get.mockRejectedValue(new Error("boom"));
  render(<TradingProfilePanel />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Trading profile unavailable.");
});
