import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MemoryPanel } from "./MemoryPanel";
import { MemorySuggestions } from "./MemorySuggestions";

const memory = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  propose: vi.fn(),
  update: vi.fn(),
  confirm: vi.fn(),
  reject: vi.fn(),
  remove: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ api: { agent: { memory } } }));

function note(id: string, text: string, status: "pending" | "confirmed" | "rejected") {
  return {
    id,
    text,
    category: "rule" as const,
    status,
    source: status === "pending" ? ("agent_proposal" as const) : ("user_command" as const),
    source_conversation_id: null,
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    reviewed_at: null,
  };
}

const sfp = note("n1", "Skips SFPs against the 4h trend", "confirmed");
const partials = note("n2", "Takes partials at 1R", "pending");

describe("MemoryPanel", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("lists pending and confirmed notes and drives every review action", async () => {
    memory.list.mockResolvedValue({ items: [partials, sfp], confirmed_limit: 50, max_chars: 280 });
    memory.confirm.mockResolvedValue({ ...partials, status: "confirmed" });
    memory.remove.mockResolvedValue(undefined);
    memory.update.mockResolvedValue(sfp);
    render(<MemoryPanel />);

    const review = await screen.findByRole("region", { name: "Waiting for your review" });
    expect(within(review).getByText("Takes partials at 1R")).toBeInTheDocument();
    const remembered = screen.getByRole("region", { name: "Remembered (1 of 50)" });
    expect(within(remembered).getByText("Skips SFPs against the 4h trend")).toBeInTheDocument();

    fireEvent.click(within(review).getByRole("button", { name: "Edit" }));
    fireEvent.change(within(review).getByLabelText("Edit note"), { target: { value: "Partials at 1R" } });
    fireEvent.click(within(review).getByRole("button", { name: "Save and confirm" }));
    await waitFor(() => expect(memory.confirm).toHaveBeenCalledWith("n2", "Partials at 1R"));

    fireEvent.click(within(remembered).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(memory.remove).toHaveBeenCalledWith("n1"));
    expect(memory.list).toHaveBeenCalledTimes(3);
  });

  it("writes a new note with its type", async () => {
    memory.list.mockResolvedValue({ items: [], confirmed_limit: 50, max_chars: 280 });
    memory.create.mockResolvedValue(sfp);
    render(<MemoryPanel />);
    expect(await screen.findByText("No notes yet")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("New note"), { target: { value: "Never trade the first 5 minutes" } });
    fireEvent.change(screen.getByLabelText("Type"), { target: { value: "rule" } });
    fireEvent.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() =>
      expect(memory.create).toHaveBeenCalledWith({ text: "Never trade the first 5 minutes", category: "rule" }),
    );
  });
});

describe("MemorySuggestions", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("is disabled without a conversation", () => {
    render(<MemorySuggestions conversationId={null} />);
    expect(screen.getByRole("button", { name: "Suggest memory notes" })).toBeDisabled();
  });

  it("shows proposals for review and reports when there is nothing new", async () => {
    memory.propose.mockResolvedValueOnce({ proposed: [partials], unavailable_reason: null });
    memory.reject.mockResolvedValueOnce({ ...partials, status: "rejected" });
    render(<MemorySuggestions conversationId="c1" />);
    fireEvent.click(screen.getByRole("button", { name: "Suggest memory notes" }));
    expect(await screen.findByText("Takes partials at 1R")).toBeInTheDocument();
    expect(memory.propose).toHaveBeenCalledWith("c1");
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByText("Rejected: Takes partials at 1R")).toBeInTheDocument();

    memory.propose.mockResolvedValueOnce({ proposed: [], unavailable_reason: null });
    fireEvent.click(screen.getByRole("button", { name: "Suggest memory notes" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Nothing new to remember from this conversation.");
  });
});
