"use client";

import { useEffect, useState } from "react";

import { MemoryNoteItem } from "@/components/agent/MemoryNoteItem";
import { ErrorState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/api/client";
import type { MemoryNote } from "@/lib/api/types";

/** End of a conversation: ask the agent for up to 3 notes and review them in place. */
export function MemorySuggestions({ conversationId }: { conversationId: string | null }) {
  const [notes, setNotes] = useState<MemoryNote[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setNotes(null);
    setMessage(null);
    setError(null);
  }, [conversationId]);

  async function run(action: () => Promise<void>, fallback: string) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(friendlyError(err, fallback));
    } finally {
      setBusy(false);
    }
  }

  const replace = (updated: MemoryNote) =>
    setNotes((current) => current?.map((note) => (note.id === updated.id ? updated : note)) ?? null);

  const suggest = () =>
    run(async () => {
      if (!conversationId) return;
      const result = await api.agent.memory.propose(conversationId);
      setNotes(result.proposed);
      setMessage(
        result.unavailable_reason ??
          (result.proposed.length ? null : "Nothing new to remember from this conversation."),
      );
    }, "Couldn't suggest memory notes.");

  return (
    <div className="space-y-2" data-testid="memory-suggestions">
      <Button type="button" variant="outline" disabled={!conversationId || busy} onClick={() => void suggest()}>
        Suggest memory notes
      </Button>
      {message ? <p role="status" className="text-caption text-text-secondary">{message}</p> : null}
      {error ? <ErrorState message={error} /> : null}
      {notes?.length ? (
        <ul className="space-y-2" aria-label="Suggested memory notes">
          {notes.map((note) =>
            note.status === "pending" ? (
              <MemoryNoteItem
                key={note.id}
                note={note}
                busy={busy}
                onConfirm={(target, text) => run(async () => replace(await api.agent.memory.confirm(target.id, text)), "Couldn't confirm the note.")}
                onReject={(target) => run(async () => replace(await api.agent.memory.reject(target.id)), "Couldn't reject the note.")}
              />
            ) : (
              <li key={note.id} className="text-caption text-text-secondary">
                {note.status === "confirmed" ? "Remembered" : "Rejected"}: {note.text}
              </li>
            ),
          )}
        </ul>
      ) : null}
    </div>
  );
}
