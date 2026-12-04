import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Idea, type IdeaRule, type IdeasResponse, researchIdeasApi } from "@/lib/api/research-ideas";
import { RESEARCH_LAB, type ResearchLabData, type ResearchRun } from "@/lib/research-lab";
import { Ideas } from "./Ideas";

function idea(n: number, status: Idea["status"], confirmedAt: string | null = null): Idea {
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    text: `Idea ${n}`,
    family: "nested",
    coins: [],
    timeframe: null,
    examples: [],
    status,
    rule: null,
    rule_source: null,
    needs_writing: false,
    drafting: false,
    draft_error: null,
    draft_prompt_id: null,
    draft_prompt_version: null,
    draft_model: null,
    drafted_at: null,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    confirmed_at: confirmedAt,
    confirmed_sha256: null,
    withdrawn_at: null,
    comments: [],
  };
}

const RULE: IdeaRule = {
  title: "Break-even at +1R",
  change: "Move the stop to break-even once price has reached +1R.",
  applies_to: "Nested trades on BTCUSDT, 30m.",
  compared_with: "The current live rules on the same trades.",
  lab_fit: "expressible",
  lab_note: "stop mode be_at_r with x 1.0",
};

const testedRun: ResearchRun = {
  ...RESEARCH_LAB.runs[0]!,
  key: "99:owner-idea:dev",
  set: "dev",
  passed: true,
  diff: 0.061,
  ciLow: 0.01,
  ciHigh: 0.11,
  losersFixed: 40,
  winnersBroken: 12,
  periodsBetter: 2,
  periodsTotal: 2,
  ideaIds: [],
};

function lab(ideaId: string | null, outcomes: ResearchLabData["ideaOutcomes"] = []): ResearchLabData {
  return { ...RESEARCH_LAB, runs: ideaId ? [{ ...testedRun, ideaIds: [ideaId] }] : [], ideaOutcomes: outcomes };
}

function response(ideas: Idea[], extra: Partial<IdeasResponse> = {}): IdeasResponse {
  return { sample: false, nightly_limit: 5, watchlist: ["BTCUSDT", "ETHUSDT"], ideas, ...extra };
}

let list: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  list = vi.spyOn(researchIdeasApi, "list").mockResolvedValue(response([]));
});
afterEach(() => vi.restoreAllMocks());

describe("Ideas tab", () => {
  it("shows loading, then the empty state and the form", async () => {
    render(<Ideas lab={lab(null)} />);
    expect(screen.getByTestId("loading-state")).toBeInTheDocument();
    expect(await screen.findByText("No ideas yet")).toBeInTheDocument();
    expect(screen.getByTestId("idea-form")).toBeInTheDocument();
    expect(screen.getByTestId("ideas-summary")).toHaveTextContent("At most 5 ideas are tested a night");
  });

  it("shows the error state and retries", async () => {
    list.mockRejectedValueOnce(new Error("boom"));
    render(<Ideas lab={lab(null)} />);
    fireEvent.click(await screen.findByRole("button", { name: /retry|try again/i }));
    expect(await screen.findByText("No ideas yet")).toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("submits the form, shows the idea drafting, and refreshes until the draft lands", async () => {
    const base = { ...idea(1, "draft"), text: "Break-even at +1R please.", coins: ["ETHUSDT"], family: "nested" as const, timeframe: "1h" as const };
    const created = { ...base, drafting: true };
    const landed = { ...base, rule: RULE, rule_source: "model" as const };
    const create = vi.spyOn(researchIdeasApi, "create").mockResolvedValue(created);
    list
      .mockResolvedValueOnce(response([]))
      .mockResolvedValueOnce(response([created]))
      .mockResolvedValue(response([landed]));
    const replace = vi.spyOn(window.history, "replaceState");
    render(<Ideas lab={lab(null)} pollMs={10} />);
    const form = await screen.findByTestId("idea-form");
    fireEvent.click(within(form).getByRole("button", { name: "Draft the precise rule" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("Describe the change");
    expect(create).not.toHaveBeenCalled();
    fireEvent.change(within(form).getByLabelText("What should change?"), { target: { value: "Break-even at +1R please." } });
    fireEvent.change(within(form).getByLabelText("Strategy"), { target: { value: "nested" } });
    fireEvent.change(within(form).getByLabelText("Timeframe (optional)"), { target: { value: "1h" } });
    fireEvent.click(within(form).getByLabelText("ETHUSDT"));
    fireEvent.click(within(form).getByRole("button", { name: "Draft the precise rule" }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({ text: "Break-even at +1R please.", family: "nested", coins: ["ETHUSDT"], timeframe: "1h", examples: [] }),
    );
    expect(await screen.findByTestId("idea-drafting")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm for tonight" })).toBeDisabled();
    const rule = await screen.findByTestId("idea-rule");
    expect(rule).toHaveTextContent("Precise rule (draft)");
    expect(rule).toHaveTextContent(RULE.change);
    expect(rule).toHaveTextContent("Yes, as written.");
    expect(screen.queryByTestId("idea-drafting")).not.toBeInTheDocument();
    expect(screen.getByTestId("idea-status")).toHaveTextContent("Draft");
    // No prefill on this visit: the URL is left alone.
    expect(replace).not.toHaveBeenCalled();
  });

  it("clears the Day review prefill from the URL once the idea is saved", async () => {
    const create = vi.spyOn(researchIdeasApi, "create").mockResolvedValue({ ...idea(9, "draft"), drafting: true });
    const replace = vi.spyOn(window.history, "replaceState");
    const prefill = { family: "nested" as const, coins: ["BTCUSDT"], timeframe: "30m" as const, example: null };
    render(<Ideas lab={lab(null)} prefill={prefill} pollMs={60_000} />);
    const form = await screen.findByTestId("idea-form");
    fireEvent.change(within(form).getByLabelText("What should change?"), { target: { value: "Break-even at +1R." } });
    fireEvent.click(within(form).getByRole("button", { name: "Draft the precise rule" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    await waitFor(() => expect(replace).toHaveBeenCalledWith(null, "", "/research?tab=ideas"));
  });

  it("explains a draft that hit the daily limit", async () => {
    list.mockResolvedValue(response([{ ...idea(8, "draft"), needs_writing: true, draft_error: "daily_limit" }]));
    render(<Ideas lab={lab(null)} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByTestId("idea-needs-writing")).toHaveTextContent("today's limit of 30 automatic drafts");
    expect(within(card).getByRole("button", { name: "Try drafting again" })).toBeDisabled();
    expect(within(card).getByRole("button", { name: "Write the precise rule" })).toBeEnabled();
  });

  it("lets the owner write a rule that needs writing, then confirm it", async () => {
    const draft = { ...idea(2, "draft"), needs_writing: true };
    list.mockResolvedValue(response([draft]));
    const update = vi.spyOn(researchIdeasApi, "update").mockResolvedValue({ ...draft, needs_writing: false, rule: RULE, rule_source: "owner" });
    const confirm = vi
      .spyOn(researchIdeasApi, "confirm")
      .mockResolvedValue({ ...draft, needs_writing: false, rule: RULE, status: "confirmed", confirmed_at: "2026-12-04T10:00:00Z" });
    render(<Ideas lab={lab(null)} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByTestId("idea-needs-writing")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Confirm for tonight" })).toBeDisabled();
    fireEvent.click(within(card).getByRole("button", { name: "Write the precise rule" }));
    fireEvent.change(within(card).getByLabelText("Short name"), { target: { value: RULE.title } });
    fireEvent.change(within(card).getByLabelText("Change (one change, fixed numbers)"), { target: { value: RULE.change } });
    fireEvent.change(within(card).getByLabelText("Applies to (which trades)"), { target: { value: RULE.applies_to } });
    fireEvent.change(within(card).getByLabelText("How the lab tests it, or what it needs"), { target: { value: RULE.lab_note } });
    fireEvent.click(within(card).getByRole("button", { name: "Save the rule" }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(draft.id, { rule: { ...RULE, compared_with: "The current live rules on the same trades." } }));
    fireEvent.click(await within(card).findByRole("button", { name: "Confirm for tonight" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(draft.id));
    expect(await within(card).findByTestId("idea-queue")).toHaveTextContent("Waiting for tonight's run (1 of 5 tonight)");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Confirmed, waiting for tonight's run");
    expect(within(card).getByTestId("idea-rule")).toHaveTextContent("Confirmed precise rule");
    expect(within(card).queryByRole("button", { name: /Edit the precise rule/ })).not.toBeInTheDocument();
  });

  it("shows a tested idea's numbers, its Results link and the phase 3 button disabled", async () => {
    const tested = { ...idea(3, "confirmed", "2026-12-01T10:00:00Z"), rule: RULE };
    list.mockResolvedValue(response([tested]));
    render(<Ideas lab={lab(tested.id)} />);
    const card = await screen.findByTestId("idea-card");
    expect(card).toHaveAttribute("data-status", "passed_dev");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Tested: passed dev");
    const result = within(card).getByTestId("idea-result");
    expect(result).toHaveTextContent("+0.061R");
    expect(result).toHaveTextContent("40 / 12");
    expect(result).toHaveTextContent("2 of 2");
    expect(within(card).getByTestId("idea-results-link")).toHaveAttribute("href", "/research?tab=results&run=99%3Aowner-idea%3Adev");
    expect(within(card).getByRole("button", { name: "Ask to apply to the bot" })).toBeDisabled();
    expect(within(card).getByText(/Coming later/)).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Withdraw" })).not.toBeInTheDocument();
  });

  it("shows an idea the lab could not express", async () => {
    const tested = { ...idea(4, "confirmed", "2026-12-01T10:00:00Z"), rule: RULE };
    list.mockResolvedValue(response([tested]));
    render(<Ideas lab={lab(null, [{ ideaId: tested.id, date: "2026-12-02", outcome: "not_expressible", note: "SFP trades are not in the sets" }])} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Tested: could not be expressed");
    expect(within(card).getByTestId("idea-result")).toHaveTextContent("SFP trades are not in the sets");
    expect(within(card).getByTestId("idea-dates")).toHaveTextContent("Tested2026-12-02");
  });

  it("withdraws a waiting idea and adds a comment", async () => {
    const waiting = { ...idea(5, "confirmed", "2026-12-04T09:00:00Z"), rule: RULE };
    list.mockResolvedValue(response([waiting]));
    const withdraw = vi.spyOn(researchIdeasApi, "withdraw").mockResolvedValue({ ...waiting, status: "withdrawn", withdrawn_at: "2026-12-04T11:00:00Z" });
    const comment = vi
      .spyOn(researchIdeasApi, "comment")
      .mockResolvedValue({ ...waiting, comments: [{ text: "Try ETH too.", created_at: "2026-12-04T10:30:00Z" }] });
    render(<Ideas lab={lab(null)} />);
    const card = await screen.findByTestId("idea-card");
    fireEvent.change(within(card).getByLabelText("Add a comment"), { target: { value: "Try ETH too." } });
    fireEvent.click(within(card).getByRole("button", { name: "Add comment" }));
    await waitFor(() => expect(comment).toHaveBeenCalledWith(waiting.id, "Try ETH too."));
    expect(await within(card).findByText("Try ETH too.")).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Withdraw" }));
    fireEvent.click(within(card).getByRole("button", { name: "Yes, withdraw" }));
    await waitFor(() => expect(withdraw).toHaveBeenCalledWith(waiting.id));
    await waitFor(() => expect(within(card).getByTestId("idea-status")).toHaveTextContent("Withdrawn"));
    expect(within(card).queryByRole("button", { name: "Withdraw" })).not.toBeInTheDocument();
    expect(within(card).getByTestId("idea-dates")).toHaveTextContent("Withdrawn2026-12-04 11:00 UTC");
  });

  it("is view-only for a guest sample", async () => {
    const sample = { ...idea(6, "draft"), rule: RULE };
    list.mockResolvedValue(response([sample], { sample: true }));
    const create = vi.spyOn(researchIdeasApi, "create");
    render(<Ideas lab={lab(null)} />);
    expect(await screen.findByText("Sample ideas with made-up data")).toBeInTheDocument();
    expect(screen.queryByTestId("idea-form")).not.toBeInTheDocument();
    const card = screen.getByTestId("idea-card");
    for (const name of ["Confirm for tonight", "Withdraw", "Add comment", "Try drafting again"]) {
      expect(within(card).queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(create).not.toHaveBeenCalled();
  });
});
