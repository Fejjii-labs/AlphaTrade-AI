"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Sheet } from "@/components/ui/sheet";
import { friendlyError } from "@/lib/api/client";
import {
  type ChartTimeframe,
  type DayReviewFeedback,
  type DayReviewSetup,
  type DayReviewVerdict,
  researchDayReviewApi,
} from "@/lib/api/research-day-review";
import {
  EVENT_LABEL,
  FAMILY_LABEL,
  formatPrice,
  OUTCOME_LABEL,
  setupResult,
  setupTitle,
  setupWindow,
  skipReasonText,
  snapTime,
} from "@/lib/research-day-review";
import { ideaFromSetupHref } from "@/lib/research-ideas";
import { cn } from "@/lib/utils";

import { CandleChart, ChartsAttribution, type ChartMarker, type ChartPriceLine } from "./CandleChart";
import { OutcomeDot, TIMEFRAME_OPTIONS } from "./CoinDayChart";
import { usePagedCandles } from "./usePagedCandles";

const PATTERN_KINDS = new Set(["pattern_start", "impulse", "pullback", "confirmation"]);

/** One line for an idea's example: when, what, what the bot did and why. */
export function setupDescription(setup: DayReviewSetup): string {
  const reason = skipReasonText(setup.skip_reason);
  const text = `${setupTitle(setup)}, ${OUTCOME_LABEL[setup.outcome].toLowerCase()}${reason ? `: ${reason}` : ""}`;
  return text.length > 200 ? `${text.slice(0, 199)}…` : text;
}
const NOTE_MAX = 280;

function useWide(): boolean {
  const [wide, setWide] = useState(true);
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const query = window.matchMedia("(min-width: 768px)");
    const update = () => setWide(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return wide;
}

/** Entry, stop and each target as labelled lines; the simulated ladder when there is one. */
export function setupPriceLines(setup: DayReviewSetup): ChartPriceLine[] {
  const sim = setup.sim;
  const entry = sim?.entry ?? setup.plan?.entry ?? null;
  const stop = sim?.stop ?? setup.plan?.stop ?? null;
  const targets =
    sim && sim.targets.length
      ? sim.targets.map((t) => ({ label: t.label, price: t.price }))
      : (setup.plan?.targets ?? []).map((price, i) => ({ label: `TP${i + 1}`, price }));
  const lines: ChartPriceLine[] = [];
  if (entry) lines.push({ price: Number(entry), title: "Entry", colorToken: "--color-accent" });
  if (stop) lines.push({ price: Number(stop), title: "Stop", colorToken: "--color-danger" });
  for (const t of targets.slice(0, 3)) lines.push({ price: Number(t.price), title: t.label, colorToken: "--color-success", dashed: true });
  return lines;
}

/** Pattern start / impulse / pullback / confirmation, the entry, each TP fill and the exit. */
export function setupMarkers(setup: DayReviewSetup, tf: ChartTimeframe): ChartMarker[] {
  const long = setup.direction !== "short";
  const out: ChartMarker[] = setup.markers
    .filter((m) => PATTERN_KINDS.has(m.kind))
    .map((m, i) => ({
      id: `${m.kind}-${i}`,
      time: snapTime(m.time, tf),
      position: long ? "belowBar" : "aboveBar",
      shape: "circle",
      colorToken: "--color-info",
      text: EVENT_LABEL[m.kind] ?? m.kind,
    }));
  for (const [i, e] of (setup.sim?.events ?? []).entries()) {
    if (e.kind === "trail" || e.kind === "breakeven") continue;
    const exit = e.kind === "stop" || e.kind === "open";
    out.push({
      id: `${e.kind}-${i}`,
      time: snapTime(e.time, tf),
      position: e.kind === "entry" ? (long ? "belowBar" : "aboveBar") : long ? "aboveBar" : "belowBar",
      shape: e.kind === "entry" ? (long ? "arrowUp" : "arrowDown") : exit ? "square" : "circle",
      colorToken: e.kind === "entry" ? "--color-accent" : exit ? (e.kind === "open" ? "--color-text-muted" : "--color-danger") : "--color-success",
      text: EVENT_LABEL[e.kind] ?? e.kind,
    });
  }
  return out;
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[length:var(--text-caption)] text-text-muted">{label}</dt>
      <dd className="font-data text-text-primary">{children}</dd>
    </div>
  );
}

function FeedbackForm({
  setup,
  day,
  readOnly,
  onSaved,
}: {
  setup: DayReviewSetup;
  day: string;
  readOnly: boolean;
  onSaved: (key: string, feedback: DayReviewFeedback | null) => void;
}) {
  const [verdict, setVerdict] = useState<DayReviewVerdict | null>(setup.feedback?.verdict ?? null);
  const [note, setNote] = useState(setup.feedback?.note ?? "");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const clear = async () => {
    setSaving(true);
    setMessage(null);
    try {
      await researchDayReviewApi.clearFeedback(setup.key);
      setVerdict(null);
      setNote("");
      onSaved(setup.key, null);
      setMessage("Verdict cleared.");
    } catch (err) {
      setMessage(friendlyError(err));
    } finally {
      setSaving(false);
    }
  };

  const save = async (next: DayReviewVerdict) => {
    setVerdict(next);
    setSaving(true);
    setMessage(null);
    try {
      const saved = await researchDayReviewApi.saveFeedback(setup.key, { day, verdict: next, note: note.trim() || null });
      onSaved(setup.key, saved);
      setMessage("Saved.");
    } catch (err) {
      setMessage(friendlyError(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section aria-label="Your verdict" className="space-y-2">
      <h3 className="text-[length:var(--text-label)] font-semibold">Your verdict</h3>
      <div className="flex flex-wrap gap-2">
        {(
          [
            ["good_call", "Good call"],
            ["bot_wrong", "Bot was wrong"],
          ] as const
        ).map(([value, label]) => (
          <Button
            key={value}
            type="button"
            size="sm"
            variant={verdict === value ? "default" : "outline"}
            aria-pressed={verdict === value}
            disabled={readOnly || saving}
            onClick={() => void save(value)}
          >
            {label}
          </Button>
        ))}
        {verdict && !readOnly ? (
          <Button type="button" size="sm" variant="ghost" disabled={saving} onClick={() => void clear()} data-testid="clear-verdict">
            Clear verdict
          </Button>
        ) : null}
        {readOnly ? (
          <Button type="button" size="sm" variant="ghost" disabled title="Ideas are off in the demo.">
            Turn into an idea
          </Button>
        ) : (
          <Link
            href={ideaFromSetupHref({ ...setup, day, description: setupDescription(setup) })}
            className={buttonVariants({ size: "sm", variant: "ghost" })}
            data-testid="turn-into-idea"
          >
            Turn into an idea
          </Link>
        )}
      </div>
      <label className="block text-[length:var(--text-caption)] text-text-muted" htmlFor={`note-${setup.key}`}>
        Short note (optional, saved with your verdict)
      </label>
      <textarea
        id={`note-${setup.key}`}
        value={note}
        maxLength={NOTE_MAX}
        rows={2}
        disabled={readOnly}
        onChange={(e) => setNote(e.target.value)}
        className="w-full rounded-control border border-border bg-surface-1 px-3 py-2 text-[length:var(--text-body)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
      />
      {readOnly ? <p className="text-[length:var(--text-caption)] text-text-muted">Verdicts are off in the demo.</p> : null}
      {message ? <p role="status" className="text-[length:var(--text-caption)] text-text-secondary">{message}</p> : null}
    </section>
  );
}

/** One setup: its own chart (15m/30m/1h/4h) with price lines and markers, the result, the
 * skip reason in plain words and the owner's verdict. A side panel, a bottom sheet on phone. */
export function SetupPanel({
  setup,
  day,
  readOnly,
  onClose,
  onFeedbackSaved,
}: {
  setup: DayReviewSetup | null;
  day: string;
  readOnly: boolean;
  onClose: () => void;
  onFeedbackSaved: (key: string, feedback: DayReviewFeedback | null) => void;
}) {
  const wide = useWide();
  return (
    <Sheet
      open={setup !== null}
      onClose={onClose}
      side={wide ? "right" : "bottom"}
      title={setup ? `${setup.symbol} · ${FAMILY_LABEL[setup.family]}` : "Setup"}
      description={setup ? setupTitle(setup) : undefined}
      className={cn(wide && "max-w-xl")}
    >
      {setup ? <PanelBody key={setup.key} setup={setup} day={day} readOnly={readOnly} onFeedbackSaved={onFeedbackSaved} /> : null}
    </Sheet>
  );
}

function PanelBody({
  setup,
  day,
  readOnly,
  onFeedbackSaved,
}: {
  setup: DayReviewSetup;
  day: string;
  readOnly: boolean;
  onFeedbackSaved: (key: string, feedback: DayReviewFeedback | null) => void;
}) {
  const [timeframe, setTimeframe] = useState<ChartTimeframe>(
    (["15m", "30m", "1h", "4h"] as const).find((tf) => tf === setup.timeframe) ?? "15m",
  );
  const window = useMemo(() => setupWindow(setup, timeframe), [setup, timeframe]);
  const { data, loading, error, reload, loadMore } = usePagedCandles(setup.symbol, timeframe, window);
  const lines = useMemo(() => setupPriceLines(setup), [setup]);
  const markers = useMemo(() => setupMarkers(setup, timeframe), [setup, timeframe]);
  const result = setupResult(setup);
  const reason = skipReasonText(setup.skip_reason);

  return (
    <div className="space-y-4" data-testid="setup-panel">
      <div className="flex flex-wrap items-center gap-2">
        <OutcomeDot outcome={setup.outcome} />
        <Badge variant={setup.outcome === "traded" ? "success" : setup.outcome === "turned_down" ? "warning" : "muted"}>
          {OUTCOME_LABEL[setup.outcome]}
        </Badge>
        {setup.stage && !setup.stage.startsWith("dline_") ? <Badge variant="muted">Stage {setup.stage}</Badge> : null}
        <SegmentedControl
          aria-label="Setup chart timeframe"
          value={timeframe}
          onChange={setTimeframe}
          options={TIMEFRAME_OPTIONS}
          className="ml-auto"
        />
      </div>
      {loading && !data ? <LoadingState label="Loading candles…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
      {data ? (
        <CandleChart
          candles={data}
          markers={markers}
          priceLines={lines}
          height={300}
          viewKey={`${setup.key}:${timeframe}`}
          onNeedMore={(edge) => void loadMore(edge)}
          ariaLabel={`${setup.symbol} ${timeframe} chart of this setup`}
        />
      ) : null}
      <ChartsAttribution />
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Fact label="Result">
          <span
            data-testid="setup-result"
            className={cn(result.value != null && result.value > 0 && "text-success", result.value != null && result.value < 0 && "text-badge-danger")}
          >
            {result.text}
          </span>
        </Fact>
        {lines.map((line) => (
          <Fact key={line.title} label={line.title}>
            {formatPrice(line.price)}
          </Fact>
        ))}
      </dl>
      {reason ? (
        <p className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-[length:var(--text-body)]" data-testid="skip-reason">
          <span className="font-semibold">Why the bot did not trade it: </span>
          {reason}
        </p>
      ) : null}
      {setup.outcome === "never_confirmed" ? (
        <p className="text-[length:var(--text-body)] text-text-secondary">The pattern never confirmed, so there was no trade to take.</p>
      ) : null}
      <FeedbackForm setup={setup} day={day} readOnly={readOnly} onSaved={onFeedbackSaved} />
    </div>
  );
}
