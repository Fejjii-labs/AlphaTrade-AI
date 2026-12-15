import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import { type ApplyRequest, type Idea, type IdeaRule, type IdeasResponse, researchIdeasApi } from "@/lib/api/research-ideas";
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
    revision: 1,
    exported_at: null,
    apply_requests: [],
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
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(draft.id, 1));
    expect(await within(card).findByTestId("idea-queue")).toHaveTextContent("Waiting for tonight's run (1 of 5 tonight)");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Confirmed, waiting for tonight's run");
    expect(within(card).getByTestId("idea-rule")).toHaveTextContent("Confirmed precise rule");
    expect(within(card).queryByRole("button", { name: /Edit the precise rule/ })).not.toBeInTheDocument();
  });

  it("shows a tested idea's numbers, its Results link and the apply button", async () => {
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
    // No confirmed hash in this fixture: nothing to pin a request to, so the button waits.
    expect(within(card).getByRole("button", { name: "Ask to apply to the bot" })).toBeDisabled();
    expect(within(card).getByText(/A pass is a lead to try on the demo, not proof/)).toBeInTheDocument();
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

  it("keeps the list and an open editor when a refresh fails, says so, and retries", async () => {
    const drafting = { ...idea(20, "draft"), text: "Drafting one", drafting: true };
    const editable = { ...idea(21, "draft"), text: "Editable one", rule: RULE };
    const landed = { ...drafting, drafting: false, rule: { ...RULE, title: "Landed draft" } };
    list
      .mockResolvedValueOnce(response([drafting, editable]))
      .mockRejectedValueOnce(new ApiError("Server error", 503, null))
      .mockRejectedValueOnce(new ApiError("Server error", 503, null))
      .mockResolvedValue(response([landed, editable]));
    render(<Ideas lab={lab(null)} pollMs={10} />);
    const cards = await screen.findAllByTestId("idea-card");
    fireEvent.click(within(cards[1]!).getByRole("button", { name: "Edit the precise rule" }));
    fireEvent.change(within(cards[1]!).getByLabelText("Short name"), { target: { value: "Half typed" } });
    expect(await screen.findByTestId("ideas-refresh-failed")).toHaveTextContent("Couldn't refresh, retrying");
    // The last list stays, and so does the editor with what was typed.
    expect(screen.getAllByTestId("idea-card")).toHaveLength(2);
    expect(screen.getByTestId("idea-drafting")).toBeInTheDocument();
    expect(screen.getByLabelText("Short name")).toHaveValue("Half typed");
    expect(screen.queryByTestId("error-state")).not.toBeInTheDocument();
    // It keeps polling (with backoff) until the refresh works again.
    expect(await screen.findByText("Landed draft")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("ideas-refresh-failed")).not.toBeInTheDocument());
    expect(list).toHaveBeenCalledTimes(4);
    expect(screen.getByLabelText("Short name")).toHaveValue("Half typed");
  });

  it("shows why drafting again failed on an idea that already has a rule", async () => {
    const withRule = { ...idea(22, "draft"), rule: RULE, rule_source: "model" as const };
    const drafting = { ...withRule, drafting: true };
    const failed = { ...withRule, draft_error: "unavailable" as const };
    list.mockResolvedValueOnce(response([withRule])).mockResolvedValue(response([failed]));
    const redraft = vi.spyOn(researchIdeasApi, "redraft").mockResolvedValue(drafting);
    render(<Ideas lab={lab(null)} pollMs={10} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).queryByTestId("idea-draft-error")).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Try drafting again" }));
    await waitFor(() => expect(redraft).toHaveBeenCalledWith(withRule.id));
    const reason = await within(card).findByTestId("idea-draft-error");
    expect(reason).toHaveTextContent("Drafting again did not work: the model could not draft it");
    expect(reason).toHaveTextContent("The precise rule below is unchanged");
    expect(within(card).queryByTestId("idea-needs-writing")).not.toBeInTheDocument();
    expect(within(card).getByTestId("idea-rule")).toHaveTextContent(RULE.change);
  });

  it.each([
    ["daily_limit", "today's limit of 30 automatic drafts is reached"],
    ["interrupted", "Drafting again did not finish"],
    ["discarded", "dropped because you changed the idea"],
  ] as const)("explains a %s redraft on a card that has a rule", async (draftError, text) => {
    list.mockResolvedValue(response([{ ...idea(23, "draft"), rule: RULE, draft_error: draftError }]));
    render(<Ideas lab={lab(null)} />);
    expect(await screen.findByTestId("idea-draft-error")).toHaveTextContent(text);
  });

  it("reloads and explains when confirm is refused because the idea changed", async () => {
    const seen = { ...idea(24, "draft"), rule: RULE, revision: 3 };
    const changed = { ...seen, rule: { ...RULE, title: "Draft from the other tab" }, revision: 4 };
    list.mockResolvedValueOnce(response([seen])).mockResolvedValue(response([changed]));
    const confirm = vi
      .spyOn(researchIdeasApi, "confirm")
      .mockRejectedValue(new ApiError("This idea changed since you opened it. Check it again, then confirm.", 409, null));
    render(<Ideas lab={lab(null)} />);
    const card = await screen.findByTestId("idea-card");
    fireEvent.click(within(card).getByRole("button", { name: "Confirm for tonight" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(seen.id, 3));
    expect(await within(card).findByText("Draft from the other tab")).toBeInTheDocument();
    expect(within(card).getByRole("alert")).toHaveTextContent("This idea changed since you opened it. Check it again, then confirm. The card has been reloaded.");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Draft");
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("never shows a withdrawn idea as drafting", async () => {
    list.mockResolvedValue(response([{ ...idea(25, "withdrawn"), drafting: true, withdrawn_at: "2026-12-04T11:00:00Z" }]));
    render(<Ideas lab={lab(null)} pollMs={10} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Withdrawn");
    expect(within(card).queryByTestId("idea-drafting")).not.toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 50));
    expect(list).toHaveBeenCalledTimes(1); // nothing to poll for
  });

  it("hides Withdraw once the idea was handed to the nightly lab run", async () => {
    const handed = { ...idea(26, "confirmed", "2026-12-04T09:00:00Z"), rule: RULE, exported_at: "2026-12-04T22:00:00Z" };
    list.mockResolvedValue(response([handed]));
    render(<Ideas lab={lab(null)} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByTestId("idea-status")).toHaveTextContent("Confirmed, waiting for tonight's run");
    expect(within(card).queryByRole("button", { name: "Withdraw" })).not.toBeInTheDocument();
    expect(within(card).getByTestId("idea-handed-to-lab")).toHaveTextContent("Handed to the nightly lab run on 2026-12-04 22:00 UTC");
  });

  it("asks to apply a passed idea, shows the request, and lets the owner mark it done", async () => {
    const SHA = "f".repeat(64);
    const passed = { ...idea(27, "confirmed", "2026-12-01T10:00:00Z"), rule: RULE, confirmed_sha256: SHA, revision: 2 };
    const open: ApplyRequest = {
      id: "11111111-1111-4111-8111-111111111111",
      idea_id: passed.id,
      status: "open",
      confirmed_sha256: SHA,
      result: {
        run_key: testedRun.key,
        status: "passed_dev",
        timestamp: testedRun.timestamp,
        fingerprint: testedRun.fingerprint,
        diff: 0.061,
        ci_low: 0.01,
        ci_high: 0.11,
        losers_fixed: 40,
        winners_broken: 12,
        periods_better: 2,
        periods_total: 2,
      },
      note: "Demo first.",
      created_at: "2026-12-04T12:00:00Z",
      resolved_at: null,
    };
    list.mockResolvedValue(response([passed]));
    const ask = vi.spyOn(researchIdeasApi, "askToApply").mockResolvedValue({ ...passed, apply_requests: [open] });
    const resolve = vi
      .spyOn(researchIdeasApi, "resolveApply")
      .mockResolvedValue({ ...passed, apply_requests: [{ ...open, status: "done", resolved_at: "2026-12-05T08:00:00Z" }] });
    render(<Ideas lab={lab(passed.id)} />);
    const card = await screen.findByTestId("idea-card");
    const button = within(card).getByRole("button", { name: "Ask to apply to the bot" });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    fireEvent.change(within(card).getByLabelText("Note for Claude (optional)"), { target: { value: " Demo first. " } });
    expect(within(card).getByText(/nothing changes on the bot until you confirm it/)).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Send request" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith(passed.id, { confirmed_sha256: SHA, result: open.result, note: "Demo first." }));
    expect(await within(card).findByTestId("apply-request-sent")).toHaveTextContent(
      "Request sent: Claude will prepare the change; nothing goes live until you confirm it.",
    );
    expect(within(card).queryByRole("button", { name: "Ask to apply to the bot" })).not.toBeInTheDocument();
    expect(within(card).getByText(/Your note: Demo first\./)).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Mark done" }));
    await waitFor(() => expect(resolve).toHaveBeenCalledWith(passed.id, open.id, "done"));
    expect(await within(card).findByTestId("apply-request-last")).toHaveTextContent("Last request marked done 2026-12-05 08:00 UTC.");
    // Resolved: a new request may be asked again.
    expect(within(card).getByRole("button", { name: "Ask to apply to the bot" })).toBeEnabled();
  });

  it("declines an open request and shows a request error", async () => {
    const SHA = "e".repeat(64);
    const passed = { ...idea(28, "confirmed", "2026-12-01T10:00:00Z"), rule: RULE, confirmed_sha256: SHA };
    const open = {
      id: "22222222-2222-4222-8222-222222222222",
      idea_id: passed.id,
      status: "open" as const,
      confirmed_sha256: SHA,
      result: { run_key: testedRun.key, status: "passed_dev" as const, timestamp: "", fingerprint: "", diff: 0, ci_low: 0, ci_high: 0, losers_fixed: 0, winners_broken: 0, periods_better: 0, periods_total: 0 },
      note: null,
      created_at: "2026-12-04T12:00:00Z",
      resolved_at: null,
    };
    list.mockResolvedValue(response([{ ...passed, apply_requests: [open] }]));
    const resolve = vi.spyOn(researchIdeasApi, "resolveApply").mockRejectedValue(new ApiError("This request is already done.", 409, null));
    render(<Ideas lab={lab(passed.id)} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByTestId("apply-request-sent")).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Decline" }));
    await waitFor(() => expect(resolve).toHaveBeenCalledWith(passed.id, open.id, "declined"));
    expect(await within(card).findByText("This request is already done.")).toBeInTheDocument();
  });

  it("keeps the apply button off for a guest", async () => {
    const passed = { ...idea(29, "confirmed", "2026-12-01T10:00:00Z"), rule: RULE, confirmed_sha256: "d".repeat(64) };
    list.mockResolvedValue(response([passed], { sample: true }));
    const ask = vi.spyOn(researchIdeasApi, "askToApply");
    render(<Ideas lab={lab(passed.id)} />);
    const card = await screen.findByTestId("idea-card");
    expect(within(card).getByRole("button", { name: "Ask to apply to the bot" })).toBeDisabled();
    expect(within(card).getByText(/Off in the demo/)).toBeInTheDocument();
    expect(ask).not.toHaveBeenCalled();
  });

  it("is view-only for a guest sample", async () => {
    const sample = { ...idea(6, "draft"), rule: RULE };
    list.mockResolvedValue(response([sample], { sample: true }));
    const create = vi.spyOn(researchIdeasApi, "create");
    render(<Ideas lab={lab(null)} />);
    expect(await screen.findByText("Sample ideas with made-up data")).toBeInTheDocument();
    expect(screen.queryByTestId("idea-form")).not.toBeInTheDocument();
    const card = await screen.findByTestId("idea-card");
    for (const name of ["Confirm for tonight", "Withdraw", "Add comment", "Try drafting again"]) {
      expect(within(card).queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(create).not.toHaveBeenCalled();
  });
});
