"use client";

import { useCallback, useState } from "react";

import { Row } from "@/components/ui/row";
import { useAsyncData } from "@/hooks/useAsyncData";
import { type LossReviewGroup, type LossReviewTally, lossReviewApi } from "@/lib/api/loss-review";

const DAY = 24 * 60 * 60 * 1000;

function shiftWeek(weekStart: string | undefined, weeks: number): string | undefined {
  if (!weekStart) return undefined;
  return new Date(Date.parse(`${weekStart}T00:00:00Z`) + weeks * 7 * DAY).toISOString().slice(0, 10);
}

function dayLabel(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
}

const rText = (r: number) => `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r).toFixed(2)}R`;

/** "4 of 5 reached 0.5R first" for one group; plain text when the best price is unknown. */
function reachedText(t: LossReviewTally): string {
  return t.half_r_known
    ? `${t.half_r_reached} of ${t.half_r_known} reached 0.5R first`
    : "best price unknown";
}

function Groups({ title, groups }: { title: string; groups: LossReviewGroup[] }) {
  if (!groups.length) return null;
  return (
    <section aria-label={`Loss review ${title.toLowerCase()}`} className="space-y-1">
      <h3 className="text-sm font-medium">{title}</h3>
      <div className="divide-y divide-border-subtle rounded-control border border-border-subtle px-3">
        {groups.map((g) => (
          <Row
            key={g.name}
            label={g.name}
            value={`${g.tally.n} ${g.tally.n === 1 ? "loser" : "losers"} · ${reachedText(g.tally)}`}
            meta={rText(g.tally.net_r)}
          />
        ))}
      </div>
    </section>
  );
}

/**
 * Trades → Stats → Loss review: why this week's losing and break-even bot trades did not
 * pay. Computed in code from the Journal and candles at entry (no model, read-only).
 */
export function LossReviewSection() {
  const [weekStart, setWeekStart] = useState<string | undefined>(undefined);
  const loader = useCallback(() => lossReviewApi.get(weekStart), [weekStart]);
  const { data, loading, error } = useAsyncData(loader, [loader]);

  // Guest sandboxes are never reviewed: show nothing at all.
  if (data && !data.available) return null;

  const t = data?.overall;
  return (
    <section aria-label="Loss review" className="space-y-3" data-testid="loss-review">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-section">Loss review</h2>
        {data ? (
          <div className="flex items-center gap-2 text-sm text-text-secondary">
            <button
              type="button"
              className="min-h-11 rounded-control border border-border px-3"
              onClick={() => setWeekStart(shiftWeek(data.week_start, -1))}
            >
              Previous week
            </button>
            <span data-testid="loss-review-week">
              {dayLabel(data.week_start)} – {dayLabel(data.week_end)}
            </span>
            <button
              type="button"
              className="min-h-11 rounded-control border border-border px-3"
              onClick={() => setWeekStart(shiftWeek(data.week_start, 1))}
            >
              Next week
            </button>
          </div>
        ) : null}
      </div>
      {loading && !data ? <p role="status">Loading loss review…</p> : null}
      {error && !data ? <p role="status">Loss review unavailable.</p> : null}
      {data && t ? (
        <>
          <p className="text-sm text-text-secondary">
            Losing and break-even bot demo trades, with what price did before the stop and what
            simple changes would have done. R is after estimated fees. Read-only.
          </p>
          <p className="text-sm font-medium" data-testid="loss-review-headline">
            {data.headline}
          </p>
          {t.n ? (
            <>
              <div className="divide-y divide-border-subtle rounded-control border border-border-subtle px-3">
                <Row label="Trades" value={`${t.n} · ${rText(t.net_r)}`} />
                <Row label="0.5R take-profit" value={`would have ended positive in ${t.half_r_positive} of ${t.n}`} />
                {t.swing_known ? (
                  <Row
                    label="Take-profit 1 at the nearest swing"
                    value={`reached in ${t.swing_reached} of ${t.swing_known}, positive in ${t.swing_positive}`}
                  />
                ) : null}
                {t.original_stop_known ? (
                  <Row
                    label="Original stop instead of break-even"
                    value={`positive in ${t.original_stop_positive} of ${t.original_stop_known}`}
                  />
                ) : null}
                {t.trend_known ? (
                  <Row label="Against the 4h trend" value={`${t.against_trend} of ${t.trend_known}`} />
                ) : null}
              </div>
              <Groups title="By strategy" groups={data.by_strategy} />
              <Groups title="By timeframe" groups={data.by_timeframe} />
              <Groups title="By coin" groups={data.by_coin} />
              <section aria-label="Loss review trades" className="space-y-1">
                <h3 className="text-sm font-medium">Trades</h3>
                <ul className="space-y-2 text-sm">
                  {data.trades.map((trade, i) => (
                    <li key={`${trade.exit_time}-${i}`} data-testid="loss-review-trade">
                      {trade.sentence}
                    </li>
                  ))}
                </ul>
              </section>
            </>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
