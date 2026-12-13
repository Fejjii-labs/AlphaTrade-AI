"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FieldError, FieldHint, Label, Select, Textarea } from "@/components/ui/input";
import { friendlyError } from "@/lib/api/client";
import { type Idea, type IdeaExample, type IdeaFamily, type IdeaTimeframe, researchIdeasApi } from "@/lib/api/research-ideas";
import { FAMILY_LABEL, type IdeaPrefill, TIMEFRAMES } from "@/lib/research-ideas";

const TEXT_MIN = 3;
const TEXT_MAX = 1000;

/** Propose an idea: plain words, family, coins, timeframe and Day review examples. On submit the
 * backend drafts the precise rule; nothing is queued until the owner confirms it on the card. */
export function IdeaForm({
  watchlist,
  prefill,
  onCreated,
}: {
  watchlist: readonly string[];
  prefill: IdeaPrefill | null;
  onCreated: (idea: Idea) => void;
}) {
  const [text, setText] = useState(prefill?.text ?? "");
  const [family, setFamily] = useState<IdeaFamily>(prefill?.family ?? "all");
  const [coins, setCoins] = useState<string[]>(prefill?.coins ?? []);
  const [timeframe, setTimeframe] = useState<IdeaTimeframe | null>(prefill?.timeframe ?? null);
  const [examples, setExamples] = useState<IdeaExample[]>(prefill?.example ? [prefill.example] : []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const choices = [...new Set([...watchlist, ...coins])];

  const toggleCoin = (coin: string) =>
    setCoins((prev) => (prev.includes(coin) ? prev.filter((c) => c !== coin) : [...prev, coin]));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const words = text.trim();
    if (words.length < TEXT_MIN) {
      setError("Describe the change in a few words.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const idea = await researchIdeasApi.create({ text: words, family, coins, timeframe, examples });
      onCreated(idea);
      setText("");
      setExamples([]);
    } catch (err) {
      setError(friendlyError(err, "Could not save the idea."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card data-testid="idea-form">
      <CardHeader>
        <CardTitle className="text-section">Propose an idea</CardTitle>
        <CardDescription>
          Say what should change in plain words. A precise, testable version is drafted for you to check and edit;
          nothing is tested until you press Confirm for tonight.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="space-y-4" onSubmit={(e) => void submit(e)} noValidate>
          <div>
            <Label htmlFor="idea-text">What should change?</Label>
            <Textarea
              id="idea-text"
              value={text}
              maxLength={TEXT_MAX}
              placeholder="For example: losers often go +1R first, then come back. Move the stop to break-even at +1R."
              onChange={(e) => setText(e.target.value)}
              aria-invalid={Boolean(error) && text.trim().length < TEXT_MIN}
              aria-describedby="idea-text-hint"
              className="mt-1"
            />
            <FieldHint id="idea-text-hint">{text.length} / {TEXT_MAX}</FieldHint>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <Label htmlFor="idea-family">Strategy</Label>
              <Select id="idea-family" className="mt-1" value={family} onChange={(e) => setFamily(e.target.value as IdeaFamily)}>
                {(["all", "nested", "dline", "sfp"] as const).map((f) => (
                  <option key={f} value={f}>{FAMILY_LABEL[f]}</option>
                ))}
              </Select>
            </div>
            <div>
              <Label htmlFor="idea-timeframe">Timeframe (optional)</Label>
              <Select
                id="idea-timeframe"
                className="mt-1"
                value={timeframe ?? ""}
                onChange={(e) => setTimeframe((e.target.value || null) as IdeaTimeframe | null)}
              >
                <option value="">Any timeframe</option>
                {TIMEFRAMES.map((tf) => (
                  <option key={tf} value={tf}>{tf}</option>
                ))}
              </Select>
            </div>
          </div>
          <fieldset>
            <legend className="text-label text-text-secondary">Coins</legend>
            <div className="mt-1 flex flex-wrap gap-2">
              <CoinChip label="All coins" checked={coins.length === 0} onChange={() => setCoins([])} />
              {choices.map((coin) => (
                <CoinChip key={coin} label={coin} checked={coins.includes(coin)} onChange={() => toggleCoin(coin)} />
              ))}
            </div>
          </fieldset>
          <div>
            <p className="text-label text-text-secondary">Examples from Day review (optional)</p>
            {examples.length ? (
              <ul className="mt-1 space-y-1" data-testid="idea-examples">
                {examples.map((ex) => (
                  <li key={ex.setup_key} className="flex items-start justify-between gap-2 rounded-control border border-border-subtle px-3 py-2 text-caption">
                    <span>
                      <span className="font-data">{ex.day} {ex.symbol} {ex.timeframe}</span> · {ex.description}
                    </span>
                    <Button type="button" size="sm" variant="ghost" onClick={() => setExamples((p) => p.filter((e) => e !== ex))}>
                      Remove
                    </Button>
                  </li>
                ))}
              </ul>
            ) : (
              <FieldHint>Open a setup in Day review and press &quot;Turn into an idea&quot; to attach it here.</FieldHint>
            )}
          </div>
          <FieldError message={error} />
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={busy}>
              {busy ? "Saving…" : "Draft the precise rule"}
            </Button>
            <span className="text-caption text-text-muted">The idea is saved at once; its precise draft appears on the card within a minute or two.</span>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function CoinChip({ label, checked, onChange }: { label: string; checked: boolean; onChange: () => void }) {
  return (
    <label
      className={`inline-flex min-h-[36px] cursor-pointer items-center gap-2 rounded-pill border px-3 text-caption ${
        checked ? "border-accent bg-surface-2 text-text-primary" : "border-border text-text-secondary"
      }`}
    >
      <input type="checkbox" className="accent-[var(--color-accent)]" checked={checked} onChange={onChange} />
      {label}
    </label>
  );
}
