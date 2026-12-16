import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { type LossReview, type LossReviewTally, lossReviewApi } from "@/lib/api/loss-review";

import { LossReviewSection } from "./LossReviewSection";
import { TradeStats } from "./TradeStats";

const tally = (over: Partial<LossReviewTally>): LossReviewTally => ({
  n: 9, net_r: -9.54, half_r_known: 9, half_r_reached: 6, half_r_positive: 6,
  swing_known: 8, swing_reached: 2, swing_positive: 2,
  original_stop_known: 2, original_stop_positive: 1, trend_known: 9, against_trend: 5, ...over,
});

const review = (over: Partial<LossReview> = {}): LossReview => ({
  available: true,
  week_start: "2026-11-16",
  week_end: "2026-11-22",
  headline: "6 of 9 losers reached 0.5R first",
  overall: tally({}),
  by_strategy: [
    { name: "D-line", tally: tally({ n: 5, half_r_reached: 4, half_r_known: 5, net_r: -5.3 }) },
    { name: "Nested Continuation", tally: tally({ n: 4, half_r_reached: 2, half_r_known: 4, net_r: -4.24 }) },
  ],
  by_timeframe: [{ name: "1h", tally: tally({ n: 9 }) }],
  by_coin: [{ name: "BTC", tally: tally({ n: 1, half_r_known: 0, half_r_reached: 0, net_r: -1.06 }) }],
  trades: [
    {
      exit_time: "2026-11-20T15:30:00Z", coin: "BTC", direction: "long", strategy_family: "D-line",
      timeframe: "1h", outcome: "loss", net_r: -1.06, best_r: 0.6, reached_half_r: true, trend: "against",
      vol_percentile: 82, swing_what_if_positive: false, half_r_what_if_positive: true,
      original_stop_what_if_positive: null,
      sentence: "BTC long (D-line 1h) lost 1.06R: price got to +0.60R before the stop, and the 4h trend was against the trade.",
    },
  ],
  ...over,
});

let get: ReturnType<typeof vi.spyOn>;
beforeEach(() => { get = vi.spyOn(lossReviewApi, "get").mockResolvedValue(review()); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("shows the weekly totals, the splits and one sentence per trade, with no ids", async () => {
  render(<LossReviewSection />);
  expect(await screen.findByTestId("loss-review-headline")).toHaveTextContent("6 of 9 losers reached 0.5R first");
  const region = within(screen.getByRole("region", { name: "Loss review" }));
  expect(region.getByTestId("loss-review-week")).toHaveTextContent("16 Nov – 22 Nov");
  expect(region.getByText("0.5R take-profit")).toBeInTheDocument();
  expect(region.getByText("would have ended positive in 6 of 9")).toBeInTheDocument();
  expect(region.getByText("reached in 2 of 8, positive in 2")).toBeInTheDocument();
  expect(region.getByText("positive in 1 of 2")).toBeInTheDocument();
  expect(region.getByText("5 of 9")).toBeInTheDocument();
  const byStrategy = within(screen.getByRole("region", { name: "Loss review by strategy" }));
  expect(byStrategy.getByText("5 losers · 4 of 5 reached 0.5R first")).toBeInTheDocument();
  expect(byStrategy.getByText("−5.30R")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Loss review by timeframe" })).getByText("1h")).toBeInTheDocument();
  // An unknown best price reads plainly instead of "0 of 0".
  expect(within(screen.getByRole("region", { name: "Loss review by coin" })).getByText("1 loser · best price unknown")).toBeInTheDocument();
  const trades = screen.getAllByTestId("loss-review-trade");
  expect(trades).toHaveLength(1);
  expect(trades[0]).toHaveTextContent("BTC long (D-line 1h) lost 1.06R");
  expect(document.body.textContent ?? "").not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}|trade_id/i);
  expect(get).toHaveBeenCalledWith(undefined);
});

it("moves between weeks", async () => {
  render(<LossReviewSection />);
  await screen.findByTestId("loss-review-headline");
  get.mockResolvedValue(review({ week_start: "2026-11-09", week_end: "2026-11-15" }));
  fireEvent.click(screen.getByRole("button", { name: "Previous week" }));
  await waitFor(() => expect(get).toHaveBeenLastCalledWith("2026-11-09"));
  await waitFor(() => expect(screen.getByTestId("loss-review-week")).toHaveTextContent("9 Nov – 15 Nov"));
  get.mockResolvedValue(review());
  fireEvent.click(screen.getByRole("button", { name: "Next week" }));
  await waitFor(() => expect(get).toHaveBeenLastCalledWith("2026-11-16"));
});

it("says so plainly for a week without losers and hides for guest sandboxes", async () => {
  get.mockResolvedValue(review({
    headline: "No losing or break-even bot trades.", overall: tally({ n: 0, net_r: 0, half_r_known: 0 }),
    by_strategy: [], by_timeframe: [], by_coin: [], trades: [],
  }));
  render(<LossReviewSection />);
  expect(await screen.findByTestId("loss-review-headline")).toHaveTextContent("No losing or break-even bot trades.");
  expect(screen.queryByTestId("loss-review-trade")).not.toBeInTheDocument();
  cleanup();
  get.mockResolvedValue(review({ available: false }));
  const { container } = render(<LossReviewSection />);
  await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(container).toBeEmptyDOMElement());
});

it("is a section of Trades → Stats on the bot tab only", async () => {
  vi.spyOn(api.journal, "statistics").mockResolvedValue({
    overall: { trade_count: 3, wins: 1, losses: 2, breakeven: 0, win_rate: 0.33, net_pnl_total: "-4", profit_factor: null, average_r: null },
    buckets: [],
  } as never);
  render(<TradeStats account="bot" />);
  expect(await screen.findByRole("region", { name: "Loss review" })).toBeInTheDocument();
  cleanup();
  render(<TradeStats account="demo" />);
  await screen.findByTestId("trade-stats");
  expect(screen.queryByRole("region", { name: "Loss review" })).not.toBeInTheDocument();
});
