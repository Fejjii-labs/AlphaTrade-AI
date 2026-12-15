import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { ApiError, NetworkError } from "@/lib/api/client";
import type { AgentAttachment } from "@/lib/api/types";

import { ALLOWANCE_FULL_MESSAGE, KnowledgeSuggestionCard, SaveToKnowledge, uploadFailure } from "./AgentAttachments";

const attachment = {
  attachment_id: "11111111-1111-4111-8111-111111111111", kind: "document", filename: "rules.txt",
  content_type: "text/plain", size_bytes: 10, warnings: [],
} as unknown as AgentAttachment;

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("uploadFailure", () => {
  it("names the allowance, size, parser and network cases and says which can be retried", () => {
    expect(uploadFailure(new ApiError("Your unsent attachment allowance is full.", 413, null)))
      .toEqual({ message: ALLOWANCE_FULL_MESSAGE, retryable: true });
    expect(uploadFailure(new ApiError("Payload too large", 413, null)))
      .toEqual({ message: "The file is too large. Files must be 5 MB or smaller.", retryable: false });
    expect(uploadFailure(new ApiError("File parsing is busy. Try the preview again shortly.", 503, null)))
      .toEqual({ message: "The file reader is busy. Retry in a moment.", retryable: true });
    expect(uploadFailure(new ApiError("Choose a PNG, JPEG or WebP image.", 422, null)))
      .toEqual({ message: "Choose a PNG, JPEG or WebP image.", retryable: false });
    expect(uploadFailure(new ApiError("The file type does not match its extension.", 422, null)).retryable).toBe(false);
    expect(uploadFailure(new ApiError("slow down", 429, null)).retryable).toBe(true);
    expect(uploadFailure(new ApiError("boom", 500, null))).toEqual({ message: "Couldn't upload the file. Try again.", retryable: true });
    expect(uploadFailure(new NetworkError("offline"))).toEqual({
      message: "Couldn't reach the server. Check your connection and retry.", retryable: true });
    expect(uploadFailure(new TypeError("Failed to fetch")).retryable).toBe(true);
  });
});

describe("Enter in the Knowledge title box", () => {
  beforeEach(() => {
    vi.spyOn(api.agent, "suggestKnowledge").mockResolvedValue({ title: "Rules", category: "general_note", summary: null });
  });

  it("saves to Knowledge and never submits the surrounding chat form", async () => {
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const preview = vi.spyOn(api.knowledge, "previewFile").mockResolvedValue({ preview_receipt: "r", extracted_text: "x", warnings: [] } as never);
    const save = vi.spyOn(api.knowledge, "importFile").mockResolvedValue({} as never);
    render(
      <form onSubmit={submit}>
        <KnowledgeSuggestionCard attachment={attachment} file={new File(["x"], "rules.txt")} />
      </form>,
    );
    const title = await screen.findByLabelText("Knowledge title");
    fireEvent.change(title, { target: { value: "My rules" } });
    fireEvent.keyDown(title, { key: "Enter" });
    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.any(File), "My rules", "general_note", "r"));
    expect(preview).toHaveBeenCalledOnce();
    expect(await screen.findByRole("status")).toHaveTextContent("Saved to Knowledge");
    expect(submit).not.toHaveBeenCalled();
  });

  it("does nothing, and still does not submit the form, when the title is empty", async () => {
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const save = vi.spyOn(api.knowledge, "importFile");
    render(
      <form onSubmit={submit}>
        <KnowledgeSuggestionCard attachment={attachment} file={new File(["x"], "rules.txt")} />
      </form>,
    );
    const title = await screen.findByLabelText("Knowledge title");
    fireEvent.change(title, { target: { value: "  " } });
    // jsdom submits a form with a submit control on implicit Enter; the card has none, so assert via the event.
    const notPrevented = fireEvent.keyDown(title, { key: "Enter" });
    expect(notPrevented).toBe(false);
    expect(save).not.toHaveBeenCalled();
    expect(submit).not.toHaveBeenCalled();
  });

  it("previews instead of submitting the form from the saved-message card", async () => {
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const preview = vi.spyOn(api.knowledge, "previewFile").mockResolvedValue({ preview_receipt: "r", extracted_text: "Body", warnings: [] } as never);
    vi.spyOn(api.agent, "attachmentContent").mockResolvedValue(new Blob(["x"]));
    render(<form onSubmit={submit}><SaveToKnowledge item={attachment} /></form>);
    fireEvent.click(screen.getByRole("button", { name: "Save to Knowledge" }));
    const title = screen.getByLabelText("Knowledge title");
    expect(fireEvent.keyDown(title, { key: "Enter" })).toBe(false);
    await waitFor(() => expect(preview).toHaveBeenCalledOnce());
    expect(submit).not.toHaveBeenCalled();
  });
});
