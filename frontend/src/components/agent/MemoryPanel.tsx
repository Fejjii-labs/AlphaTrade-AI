"use client";

import { useCallback, useEffect, useState } from "react";

import { MEMORY_NOTE_MAX_CHARS, MemoryNoteItem } from "@/components/agent/MemoryNoteItem";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label, Select, Textarea } from "@/components/ui/input";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/api/client";
import type { MemoryNote, MemoryNoteCategory, MemoryNoteList } from "@/lib/api/types";

const CATEGORIES: MemoryNoteCategory[] = ["preference", "rule", "habit", "insight"];

/** Agent > Memory: review, write, edit and delete the notes the agent recalls. */
export function MemoryPanel() {
  const [data, setData] = useState<MemoryNoteList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState("");
  const [category, setCategory] = useState<MemoryNoteCategory>("preference");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api.agent.memory.list());
      setError(null);
    } catch (err) {
      setError(friendlyError(err, "Couldn't load memory."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(action: () => Promise<unknown>, fallback: string) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
    } catch (err) {
      setError(friendlyError(err, fallback));
    } finally {
      setBusy(false);
    }
  }

  const pending = data?.items.filter((note) => note.status === "pending") ?? [];
  const confirmed = data?.items.filter((note) => note.status === "confirmed") ?? [];
  const actions = {
    onConfirm: (note: MemoryNote, text?: string) => run(() => api.agent.memory.confirm(note.id, text), "Couldn't confirm the note."),
    onReject: (note: MemoryNote) => run(() => api.agent.memory.reject(note.id), "Couldn't reject the note."),
    onSave: (note: MemoryNote, text: string) => run(() => api.agent.memory.update(note.id, { text }), "Couldn't save the note."),
    onDelete: (note: MemoryNote) => run(() => api.agent.memory.remove(note.id), "Couldn't delete the note."),
  };

  return (
    <div className="space-y-4" data-testid="agent-memory">
      <Card>
        <CardHeader>
          <CardTitle>Memory</CardTitle>
          <CardDescription>
            Short notes about how you trade. The agent reads your confirmed notes in every conversation and can
            remind you of them. Say &quot;remember that…&quot; in chat, or write one here. Secrets are removed.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form
            className="space-y-2"
            onSubmit={(event) => {
              event.preventDefault();
              const text = draft.trim();
              if (!text) return;
              void run(async () => {
                await api.agent.memory.create({ text, category });
                setDraft("");
              }, "Couldn't save the note.");
            }}
          >
            <Label htmlFor="memory-new-note">New note</Label>
            <Textarea
              id="memory-new-note"
              value={draft}
              maxLength={MEMORY_NOTE_MAX_CHARS}
              placeholder="Prefers stops beyond the wick plus 1 ATR"
              onChange={(event) => setDraft(event.target.value)}
            />
            <div className="flex flex-wrap items-end gap-2">
              <div className="space-y-1">
                <Label htmlFor="memory-new-category">Type</Label>
                <Select
                  id="memory-new-category"
                  value={category}
                  onChange={(event) => setCategory(event.target.value as MemoryNoteCategory)}
                >
                  {CATEGORIES.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </Select>
              </div>
              <Button type="submit" disabled={busy || !draft.trim()}>
                Add note
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {error ? <ErrorState message={error} onRetry={() => void load()} /> : null}
      {loading && !data ? <LoadingState /> : null}

      {pending.length ? (
        <section aria-labelledby="memory-pending" className="space-y-2">
          <h2 id="memory-pending" className="text-label text-text-secondary">
            Waiting for your review
          </h2>
          <ul className="space-y-2">
            {pending.map((note) => (
              <MemoryNoteItem key={`${note.id}:${note.updated_at}`} note={note} busy={busy} {...actions} />
            ))}
          </ul>
        </section>
      ) : null}

      {data ? (
        <section aria-labelledby="memory-confirmed" className="space-y-2">
          <h2 id="memory-confirmed" className="text-label text-text-secondary">
            Remembered ({confirmed.length} of {data.confirmed_limit})
          </h2>
          {confirmed.length ? (
            <ul className="space-y-2">
              {confirmed.map((note) => (
                <MemoryNoteItem key={`${note.id}:${note.updated_at}`} note={note} busy={busy} {...actions} />
              ))}
            </ul>
          ) : (
            <EmptyState title="No notes yet" description="Confirmed notes appear here." />
          )}
        </section>
      ) : null}
    </div>
  );
}
