"use client";

import Link from "next/link";
import { useState } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/input";
import { friendlyError } from "@/lib/api/client";
import { researchWeekReviewApi, type WeekNote } from "@/lib/api/research-week-review";
import { ideaFromNoteHref, timeText } from "@/lib/research-week-review";

export const NOTE_MAX = 4000;

/** The week's conclusions: kept for good (the charts and numbers are not). */
export function WeekNotes({ weekStart, note, readOnly }: { weekStart: string; note: WeekNote; readOnly: boolean }) {
  const [text, setText] = useState(note.text);
  const [saved, setSaved] = useState<WeekNote>(note);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const dirty = text.trim() !== saved.text.trim();

  const save = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const result = await researchWeekReviewApi.saveNote(weekStart, text);
      setSaved(result);
      setText(result.text);
      setMessage("Saved.");
    } catch (err) {
      setMessage(friendlyError(err, "Could not save the conclusions."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card data-testid="week-notes">
      <CardHeader>
        <CardTitle className="text-section">Conclusions for this week</CardTitle>
        <CardDescription>
          Write what you learned. This text is kept for good; the charts and numbers above are worked out again each
          time you open a week.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <label htmlFor="week-note" className="sr-only">Conclusions for this week</label>
        <Textarea
          id="week-note"
          value={text}
          rows={6}
          maxLength={NOTE_MAX}
          disabled={readOnly}
          placeholder="For example: three of the four stops were hit and price then reached TP1. Test a stop beyond the last swing."
          onChange={(e) => setText(e.target.value)}
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" disabled={readOnly || busy || !dirty} onClick={() => void save()}>
            {busy ? "Saving…" : "Save conclusions"}
          </Button>
          {readOnly || !text.trim() || dirty ? (
            <Button type="button" size="sm" variant="ghost" disabled title={readOnly ? "Ideas are off in the demo." : dirty ? "Save the conclusions first." : "Write something first."}>
              Turn into an idea
            </Button>
          ) : (
            <Link href={ideaFromNoteHref(text, weekStart)} className={buttonVariants({ size: "sm", variant: "ghost" })} data-testid="turn-into-idea">
              Turn into an idea
            </Link>
          )}
          <span className="text-[length:var(--text-caption)] text-text-muted">{text.length}/{NOTE_MAX}</span>
          {saved.updated_at ? <span className="text-[length:var(--text-caption)] text-text-muted">Last saved {timeText(saved.updated_at)} UTC</span> : null}
        </div>
        {readOnly ? <p className="text-[length:var(--text-caption)] text-text-muted">Conclusions are off in the demo.</p> : null}
        {message ? <p role="status" className="text-[length:var(--text-caption)] text-text-secondary">{message}</p> : null}
        <p className="text-[length:var(--text-caption)] text-text-muted">
          &quot;Turn into an idea&quot; opens the Ideas form with this text. Nothing is tested until you confirm the idea there.
        </p>
      </CardContent>
    </Card>
  );
}
