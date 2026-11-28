"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select, Textarea } from "@/components/ui/input";
import { friendlyError } from "@/lib/api/client";
import { journalTradeApi, type JournalSfpDetails } from "@/lib/api/journal-trade";

/** A trade counts as SFP when a tag is "sfp" or its strategy tag names SFP (matches the API). */
export function isSfpTrade(trade: { tags?: string[] | null; strategy_label?: string | null }): boolean {
  if ((trade.tags ?? []).some((tag) => tag.trim().toLowerCase() === "sfp")) return true;
  return /\bsfp\b|swing\s+failure/i.test(trade.strategy_label ?? "");
}

const LEVELS: Array<[string, string]> = [
  ["daily_high", "Daily high"], ["daily_low", "Daily low"],
  ["weekly_high", "Weekly high"], ["weekly_low", "Weekly low"],
  ["poc", "POC"], ["vah", "VAH"], ["val", "VAL"], ["vwap", "VWAP"],
];
const TRIGGERS: Array<[string, string]> = [
  ["reclaim_close", "Reclaim close"], ["ltf_bos", "LTF break of structure"],
  ["volume_spike", "Volume spike"], ["retest", "Retest"],
];
const TEXT_FIELDS = [
  "level_timeframe", "level_age_days", "level_tests", "htf_bias", "session", "time_tunis",
  "entry_timeframe", "order_type", "stop_reason", "target_reason", "planned_r",
  "management_notes", "screenshot", "level_type",
] as const;
type TextField = (typeof TEXT_FIELDS)[number];

function initial(details: JournalSfpDetails | null | undefined): Record<TextField, string> {
  return Object.fromEntries(
    TEXT_FIELDS.map((key) => [key, details?.[key] == null ? "" : String(details[key])]),
  ) as Record<TextField, string>;
}

/** Optional "SFP details" on a Journal trade tagged sfp. Every field may stay empty. */
export function SfpDetailsForm({ tradeId, details, onSaved }: {
  tradeId: string;
  details: JournalSfpDetails | null | undefined;
  onSaved: () => Promise<void> | void;
}) {
  const [values, setValues] = useState(() => initial(details));
  const [triggers, setTriggers] = useState<string[]>(() => details?.triggers ?? []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const pending = useRef(false);
  const set = (key: TextField) => (event: { target: { value: string } }) => {
    setValues((current) => ({ ...current, [key]: event.target.value }));
    setSaved(false);
  };
  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (pending.current) return;
    pending.current = true;
    setSaving(true);
    setError(null);
    setSaved(false);
    const body: Record<string, unknown> = { triggers };
    for (const key of TEXT_FIELDS) {
      const value = values[key].trim();
      if (!value) continue;
      body[key] = key === "level_tests" ? Number(value) : value;
    }
    try {
      await journalTradeApi.setSfpDetails(tradeId, body as JournalSfpDetails);
      setSaved(true);
      await onSaved();
    } catch (err) {
      setError(friendlyError(err, "SFP details could not be saved."));
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }
  const text = (key: TextField, label: string, props: React.ComponentProps<"input"> = {}) => (
    <div className="space-y-1">
      <Label htmlFor={`sfp-${key}`}>{label}</Label>
      <Input id={`sfp-${key}`} value={values[key]} disabled={saving} onChange={set(key)} {...props} />
    </div>
  );
  const select = (key: TextField, label: string, options: Array<[string, string]>) => (
    <div className="space-y-1">
      <Label htmlFor={`sfp-${key}`}>{label}</Label>
      <Select id={`sfp-${key}`} value={values[key]} disabled={saving} onChange={set(key)}>
        <option value="">—</option>
        {options.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </Select>
    </div>
  );
  return (
    <Card data-testid="journal-sfp-details">
      <CardHeader><CardTitle>SFP details</CardTitle></CardHeader>
      <CardContent>
        <form onSubmit={(event) => void save(event)} className="space-y-4">
          <p className="text-sm text-text-secondary">Optional. The in-app agent reads these notes when you ask about this trade.</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {select("level_type", "Level", LEVELS)}
            {text("level_timeframe", "Level timeframe", { maxLength: 12, placeholder: "1D, 1W, 4h" })}
            {text("level_age_days", "Level age (days)", { inputMode: "decimal" })}
            {text("level_tests", "Times tested", { inputMode: "numeric" })}
            {select("htf_bias", "Higher-timeframe bias", [["bullish", "Bullish"], ["bearish", "Bearish"], ["neutral", "Neutral"]])}
            {select("session", "Session", [["asia", "Asia"], ["london", "London"], ["new_york", "New York"], ["other", "Other"]])}
            {text("time_tunis", "Time (Tunis)", { placeholder: "09:30", maxLength: 5 })}
            {text("entry_timeframe", "Entry timeframe", { maxLength: 12, placeholder: "15m" })}
            {select("order_type", "Order type", [["market", "Market"], ["limit", "Limit"], ["stop", "Stop"]])}
            {text("planned_r", "Planned R", { inputMode: "decimal" })}
          </div>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Trigger</legend>
            <div className="flex flex-wrap gap-4">
              {TRIGGERS.map(([value, name]) => (
                <label key={value} className="flex min-h-11 items-center gap-2 text-sm">
                  <input type="checkbox" checked={triggers.includes(value)} disabled={saving}
                    onChange={(event) => {
                      setSaved(false);
                      setTriggers((current) => event.target.checked
                        ? [...current, value] : current.filter((item) => item !== value));
                    }} />
                  {name}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {text("stop_reason", "Why the stop is there", { maxLength: 300 })}
            {text("target_reason", "Why the target is there", { maxLength: 300 })}
          </div>
          <div className="space-y-1">
            <Label htmlFor="sfp-management_notes">Management notes</Label>
            <Textarea id="sfp-management_notes" value={values.management_notes} maxLength={2000}
              disabled={saving} onChange={set("management_notes")} />
          </div>
          {text("screenshot", "Screenshot, in one line", { maxLength: 300, placeholder: "What the chart shows (the agent cannot see images)" })}
          <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save SFP details"}</Button>
          {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
          {saved ? <p role="status" className="text-sm text-success">SFP details saved.</p> : null}
        </form>
      </CardContent>
    </Card>
  );
}
