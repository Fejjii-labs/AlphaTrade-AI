"use client";

import { useEffect, useState } from "react";
import { FileText, X } from "lucide-react";
import { ApiError, NetworkError } from "@/lib/api/client";
import { api } from "@/lib/api";
import type { AgentAttachment, FileImportPreview, KnowledgeSuggestion } from "@/lib/api/types";
import { Button } from "@/components/ui/button";
import { Input, Select, Textarea } from "@/components/ui/input";

export const ATTACHMENT_ACCEPT = ".png,.jpg,.jpeg,.webp,.pdf,.docx,.md,.txt";
export const MAX_ATTACHMENTS = 4;
const MAX_BYTES = 5 * 1024 * 1024;
const IMAGE_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);
const DOCUMENT_EXTENSIONS = new Set(["pdf", "docx", "md", "txt"]);

/** A file chosen in the composer: uploading, ready (stored), or failed. */
export type PendingAttachment = {
  key: string;
  file: File;
  status: "uploading" | "ready" | "error";
  attachment?: AgentAttachment;
  error?: string;
  /** True when the upload itself failed (not a client-side rejection), so it can be tried again. */
  retryable?: boolean;
};

export const UPLOAD_FAILED_MESSAGE = "Couldn't upload the file. Try again.";
export const ALLOWANCE_FULL_MESSAGE =
  "Your attachment allowance is full. Remove files you no longer need, or wait: unsent files are cleared after 24 hours.";

/**
 * The reason an upload failed, in words, and whether trying the same file again can help.
 * Network and server trouble and a full allowance are retryable; a file the server rejected is not.
 */
export function uploadFailure(error: unknown): { message: string; retryable: boolean } {
  if (error instanceof ApiError) {
    if (error.status === 413 && /unsent|allowance/i.test(error.message)) {
      return { message: ALLOWANCE_FULL_MESSAGE, retryable: true };
    }
    if (error.status === 413) return { message: "The file is too large. Files must be 5 MB or smaller.", retryable: false };
    if (error.status === 429) return { message: "Too many uploads at once. Wait a moment, then retry.", retryable: true };
    if (error.status === 503 || /parsing is busy/i.test(error.message)) {
      return { message: "The file reader is busy. Retry in a moment.", retryable: true };
    }
    if (error.status === 401 || error.status === 403) return { message: "You can't attach files right now.", retryable: false };
    if (error.status >= 400 && error.status < 500) {
      return { message: error.message || UPLOAD_FAILED_MESSAGE, retryable: false };
    }
    return { message: UPLOAD_FAILED_MESSAGE, retryable: true };
  }
  if (error instanceof NetworkError || error instanceof TypeError) {
    return { message: "Couldn't reach the server. Check your connection and retry.", retryable: true };
  }
  return { message: UPLOAD_FAILED_MESSAGE, retryable: true };
}

/** Client-side check before upload; the server repeats every check. */
export function attachmentProblem(file: File): string | null {
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  const image = IMAGE_TYPES.has(file.type) || ["png", "jpg", "jpeg", "webp"].includes(extension);
  if (!image && !DOCUMENT_EXTENSIONS.has(extension)) {
    return "Use a PNG, JPEG or WebP image, or a PDF, DOCX, MD or TXT file.";
  }
  if (file.size === 0 || file.size > MAX_BYTES) return "Files must be between 1 byte and 5 MB.";
  return null;
}

function formatSize(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function isImageFile(file: File): boolean {
  return IMAGE_TYPES.has(file.type);
}

function LocalThumbnail({ file }: { file: File }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (typeof URL.createObjectURL !== "function") return;
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);
  // Local blob URLs cannot go through next/image optimization.
  // eslint-disable-next-line @next/next/no-img-element
  return url ? <img src={url} alt={file.name} className="h-14 w-14 rounded-control object-cover" /> : null;
}

/** Composer tray: thumbnails for images, chips for documents, each removable. */
export function PendingAttachmentTray({
  items, onRemove, onRetry, disabled,
}: { items: PendingAttachment[]; onRemove: (key: string) => void; onRetry?: (key: string) => void; disabled?: boolean }) {
  if (items.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Attached files" data-testid="agent-pending-attachments">
      {items.map((item) => (
        <li key={item.key}
          className="flex flex-wrap items-center gap-2 rounded-control border border-border-subtle bg-surface-0 p-1.5 pr-1 text-sm">
          {isImageFile(item.file) ? <LocalThumbnail file={item.file} />
            : <FileText className="h-5 w-5 shrink-0 text-text-secondary" aria-hidden="true" />}
          <span className="min-w-0">
            <span className="block max-w-40 truncate">{item.file.name}</span>
            <span className={item.status === "error" ? "block text-caption text-danger" : "block text-caption text-text-muted"}>
              {item.status === "uploading" ? "Uploading…" : item.status === "error" ? item.error : formatSize(item.file.size)}
            </span>
          </span>
          {item.status === "error" && item.retryable && onRetry ? (
            <button type="button" disabled={disabled}
              className="inline-flex h-8 items-center rounded-control px-2 text-caption text-text-secondary hover:bg-surface-2 disabled:opacity-50"
              aria-label={`Retry ${item.file.name}`} onClick={() => onRetry(item.key)}>
              Retry
            </button>
          ) : null}
          {item.status === "ready" && item.attachment?.kind === "document" ? (
            <KnowledgeSuggestionCard attachment={item.attachment} file={item.file} />
          ) : null}
          <button type="button" disabled={disabled}
            className="inline-flex h-8 w-8 items-center justify-center rounded-control text-text-secondary hover:bg-surface-2 disabled:opacity-50"
            aria-label={`Remove ${item.file.name}`} onClick={() => onRemove(item.key)}>
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Attachments stored on a user message (transcript payload). */
export function messageAttachments(payload: Record<string, unknown> | null | undefined): AgentAttachment[] {
  const detail = payload?.interactive_agent as Record<string, unknown> | undefined;
  const items = detail?.attachments;
  if (!Array.isArray(items)) return [];
  return items.filter((item): item is AgentAttachment =>
    typeof item === "object" && item !== null &&
    typeof (item as AgentAttachment).attachment_id === "string" &&
    typeof (item as AgentAttachment).filename === "string");
}

function StoredThumbnail({ item }: { item: AgentAttachment }) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | null = null;
    api.agent.attachmentContent(item.attachment_id, { signal: controller.signal })
      .then((blob) => {
        if (typeof URL.createObjectURL !== "function") return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [item.attachment_id]);
  if (url) {
    return (
      <a href={url} target="_blank" rel="noreferrer" className="block">
        {/* eslint-disable-next-line @next/next/no-img-element -- authenticated blob URL */}
        <img src={url} alt={item.filename} className="max-h-48 max-w-full rounded-control border border-border-subtle object-contain" />
      </a>
    );
  }
  return <span className="text-caption text-text-muted">{failed ? `${item.filename} (unavailable)` : item.filename}</span>;
}

const KNOWLEDGE_CATEGORIES = [
  ["trading_playbook", "Trading playbook"],
  ["risk_policy", "Risk policy"],
  ["general_note", "General note"],
] as const;

function categoryLabel(category: string): string {
  return KNOWLEDGE_CATEGORIES.find(([value]) => value === category)?.[1] ?? "General note";
}

/** Save a chat document to Knowledge through the existing preview and approval flow. */
export function SaveToKnowledge({ item }: { item: AgentAttachment }) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(item.filename.replace(/\.[^.]+$/, ""));
  const [category, setCategory] = useState<string>("general_note");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<FileImportPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  async function loadPreview() {
    setBusy(true);
    setError(null);
    try {
      const source = file ?? new File([await api.agent.attachmentContent(item.attachment_id)], item.filename, { type: item.content_type });
      setFile(source);
      setPreview(await api.knowledge.previewFile(source, title.trim(), category));
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Preview failed.");
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!file || !preview) return;
    setBusy(true);
    setError(null);
    try {
      await api.knowledge.importFile(file, title.trim(), category, preview.preview_receipt);
      setSaved(true);
      setOpen(false);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  }

  if (saved) return <p className="text-caption text-success" role="status">Saved to Knowledge.</p>;
  if (!open) {
    return <Button type="button" variant="ghost" className="h-9 px-2 text-sm" onClick={() => setOpen(true)}>Save to Knowledge</Button>;
  }
  return (
    <div className="mt-2 w-full space-y-2 rounded-control border border-border-subtle p-3 text-sm" data-testid="agent-save-to-knowledge">
      <div className="flex flex-wrap gap-2">
        <Input aria-label="Knowledge title" value={title} maxLength={255} className="min-w-0 flex-1"
          onKeyDown={(event) => {
            if (event.key !== "Enter") return;
            // Enter here never submits an enclosing form (the chat composer).
            event.preventDefault();
            event.stopPropagation();
            if (!busy && title.trim() && !preview) void loadPreview();
          }}
          onChange={(event) => { setTitle(event.target.value); setPreview(null); }} />
        <Select aria-label="Knowledge category" value={category}
          onChange={(event) => { setCategory(event.target.value); setPreview(null); }}>
          {KNOWLEDGE_CATEGORIES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </div>
      {preview ? (
        <>
          <Textarea aria-label="Extracted text" readOnly rows={6} value={preview.extracted_text} />
          {preview.warnings.map((warning) => <p key={warning} className="text-warning">{warning}</p>)}
          <p className="text-text-secondary">Review the text above. Nothing is saved until you confirm.</p>
        </>
      ) : null}
      {error ? <p role="alert" className="text-danger">{error}</p> : null}
      <div className="flex flex-wrap gap-2">
        {preview
          ? <Button type="button" disabled={busy} onClick={() => void save()}>Confirm and save</Button>
          : <Button type="button" variant="outline" disabled={busy || !title.trim()} onClick={() => void loadPreview()}>
            {busy ? "Preparing preview…" : "Preview"}
          </Button>}
        <Button type="button" variant="ghost" disabled={busy} onClick={() => { setOpen(false); setPreview(null); }}>Cancel</Button>
      </div>
    </div>
  );
}

/** Fallback when the suggestion can't be loaded: the file name and the General note category. */
function fallbackSuggestion(filename: string): KnowledgeSuggestion {
  const title = filename.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim();
  return { title: title || "Untitled document", category: "general_note", summary: null };
}

/**
 * Shown on an uploaded document in the composer tray: a suggested title, category and one-line summary,
 * and one button that saves it. The click is the confirmation; the preview receipt is fetched behind it.
 * Images never get this card.
 */
export function KnowledgeSuggestionCard({ attachment, file }: { attachment: AgentAttachment; file: File }) {
  const [suggestion, setSuggestion] = useState<KnowledgeSuggestion | null>(null);
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState<string>("general_note");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const apply = (value: KnowledgeSuggestion) => {
      setSuggestion(value);
      setTitle(value.title);
      setCategory(value.category);
    };
    api.agent.suggestKnowledge(attachment.attachment_id, { signal: controller.signal })
      .then(apply)
      .catch(() => { if (!controller.signal.aborted) apply(fallbackSuggestion(attachment.filename)); });
    return () => controller.abort();
  }, [attachment.attachment_id, attachment.filename]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const preview = await api.knowledge.previewFile(file, title.trim(), category);
      await api.knowledge.importFile(file, title.trim(), category, preview.preview_receipt);
      setSaved(categoryLabel(category));
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Couldn't save this file. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (saved) return <p className="text-caption text-success" role="status">Saved to Knowledge as {saved}.</p>;
  if (!suggestion) return <p className="text-caption text-text-muted">Reading the document…</p>;
  return (
    <div className="mt-1 w-full space-y-2 text-sm" data-testid="agent-knowledge-suggestion">
      {suggestion.summary ? <p className="text-text-secondary">{suggestion.summary}</p> : null}
      <div className="flex flex-wrap gap-2">
        <Input aria-label="Knowledge title" value={title} maxLength={255} className="min-w-0 flex-1"
          onKeyDown={(event) => {
            if (event.key !== "Enter") return;
            // Enter saves to Knowledge; it must never submit the chat form around this card.
            event.preventDefault();
            event.stopPropagation();
            if (!busy && title.trim()) void save();
          }}
          onChange={(event) => setTitle(event.target.value)} />
        <Select aria-label="Knowledge category" value={category} onChange={(event) => setCategory(event.target.value)}>
          {KNOWLEDGE_CATEGORIES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </div>
      {attachment.warnings?.map((warning) => <p key={warning} className="text-warning">{warning}</p>)}
      {error ? <p role="alert" className="text-danger">{error}</p> : null}
      <Button type="button" variant="outline" disabled={busy || !title.trim()} onClick={() => void save()}>
        {busy ? "Saving…" : `Save to Knowledge as ${categoryLabel(category)}`}
      </Button>
    </div>
  );
}

/** Images and documents shown on a sent user message. */
export function MessageAttachments({ items }: { items: AgentAttachment[] }) {
  if (items.length === 0) return null;
  const images = items.filter((item) => item.kind === "image");
  const documents = items.filter((item) => item.kind === "document");
  return (
    <div className="mt-2 space-y-2" data-testid="agent-message-attachments">
      {images.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {images.map((item) => <StoredThumbnail key={item.attachment_id} item={item} />)}
        </div>
      ) : null}
      {documents.map((item) => (
        <div key={item.attachment_id} className="flex flex-wrap items-center gap-2 text-sm">
          <span className="inline-flex items-center gap-1.5 rounded-control border border-border-subtle bg-surface-0 px-2 py-1">
            <FileText className="h-4 w-4 text-text-secondary" aria-hidden="true" />
            <span className="max-w-56 truncate">{item.filename}</span>
          </span>
          <SaveToKnowledge item={item} />
        </div>
      ))}
    </div>
  );
}
