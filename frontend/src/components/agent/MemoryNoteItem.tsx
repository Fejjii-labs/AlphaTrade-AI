"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label, Textarea } from "@/components/ui/input";
import type { MemoryNote } from "@/lib/api/types";

export const MEMORY_NOTE_MAX_CHARS = 280;

export type MemoryNoteActions = {
  /** Pending notes: confirm, optionally with edited text. */
  onConfirm?: (note: MemoryNote, text?: string) => Promise<void>;
  onReject?: (note: MemoryNote) => Promise<void>;
  /** Confirmed notes: save edited text. */
  onSave?: (note: MemoryNote, text: string) => Promise<void>;
  onDelete?: (note: MemoryNote) => Promise<void>;
};

/** One memory note with the review actions its status allows. */
export function MemoryNoteItem({ note, busy, ...actions }: { note: MemoryNote; busy: boolean } & MemoryNoteActions) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(note.text);
  const pending = note.status === "pending";
  const fieldId = `memory-note-${note.id}`;

  async function save() {
    const value = text.trim();
    if (!value) return;
    if (pending) await actions.onConfirm?.(note, value === note.text ? undefined : value);
    else await actions.onSave?.(note, value);
    setEditing(false);
  }

  return (
    <li className="space-y-2 rounded-control border border-border-subtle bg-surface-1 p-3" data-testid="memory-note">
      <div className="flex flex-wrap items-center gap-2">
        <Badge>{note.category}</Badge>
        {pending ? <span className="text-caption text-text-secondary">Suggested by the agent. Not used until you confirm it.</span> : null}
      </div>
      {editing ? (
        <div className="space-y-1">
          <Label htmlFor={fieldId}>Edit note</Label>
          <Textarea
            id={fieldId}
            value={text}
            maxLength={MEMORY_NOTE_MAX_CHARS}
            onChange={(event) => setText(event.target.value)}
          />
        </div>
      ) : (
        <p className="text-body text-text-primary">{note.text}</p>
      )}
      <div className="flex flex-wrap gap-2">
        {editing ? (
          <>
            <Button size="sm" disabled={busy || !text.trim()} onClick={() => void save()}>
              {pending ? "Save and confirm" : "Save"}
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => { setText(note.text); setEditing(false); }}>
              Cancel
            </Button>
          </>
        ) : (
          <>
            {pending ? (
              <Button size="sm" disabled={busy} onClick={() => void actions.onConfirm?.(note)}>
                Confirm
              </Button>
            ) : null}
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => setEditing(true)}>
              Edit
            </Button>
            {pending ? (
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void actions.onReject?.(note)}>
                Reject
              </Button>
            ) : (
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void actions.onDelete?.(note)}>
                Delete
              </Button>
            )}
          </>
        )}
      </div>
    </li>
  );
}
