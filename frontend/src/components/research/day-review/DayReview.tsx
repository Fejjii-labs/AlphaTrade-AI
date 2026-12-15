"use client";

import { useCallback, useMemo, useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import {
  type DayReview as DayReviewData,
  type DayReviewFamily,
  type DayReviewFeedback,
  type DayReviewGate,
  type DayReviewOutcome,
  researchDayReviewApi,
} from "@/lib/api/research-day-review";
import {
  ALL_FILTERS,
  coinsOf,
  type DayReviewFilters,
  FAMILY_LABEL,
  filterSetups,
  formatR,
  OUTCOME_LABEL,
  summaryLine,
  todayUtc,
} from "@/lib/research-day-review";
import { cn } from "@/lib/utils";

import { ChartsAttribution } from "./CandleChart";
import { CoinDayChart, OutcomeDot } from "./CoinDayChart";
import { SetupPanel } from "./SetupPanel";

const SELECT =
  "h-10 rounded-control border border-border bg-surface-1 px-3 text-[length:var(--text-body)] text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus";

function ladderText(review: DayReviewData): string | null {
  const l = review.ladder;
  if (!l) return null;
  const families = l.ladder_families.length ? l.ladder_families.join(", ") : "none";
  return `Live ladder used: stepped exits for ${families}; TP1 ${l.tp1_r}R, TP2 ${
    l.nested_targets === "first_level" ? "first level (measured move or 4x-chart swing)" : "measured move"
  }, runner trails the last ${l.runner_lookback_bars} closed candles; break-even after TP1 ${l.breakeven ? "on" : "off"}.`;
}

export function WhatIfTable({ gates, onOpen, setupsByKey }: {
  gates: readonly DayReviewGate[];
  onOpen: (key: string) => void;
  setupsByKey: ReadonlyMap<string, string>;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-section">What if a gate were off</CardTitle>
        <CardDescription>
          The day&apos;s turned-down setups, grouped by the gate that refused them, and how they would have done
          with the live ladder. Only the recorded refusal is known: another gate might also have refused a setup.
        </CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full min-w-[520px] text-left text-[length:var(--text-body)]" data-testid="what-if-table">
          <thead className="text-[length:var(--text-caption)] text-text-muted">
            <tr>
              <th className="py-2 pr-3 font-medium">Gate off</th>
              <th className="py-2 pr-3 text-right font-medium">Refused</th>
              <th className="py-2 pr-3 text-right font-medium">Simulated</th>
              <th className="py-2 pr-3 text-right font-medium">Wins / losses</th>
              <th className="py-2 pr-3 text-right font-medium">Total</th>
              <th className="py-2 font-medium">Setups</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border-subtle">
            {gates.map((g) => (
              <tr key={g.gate}>
                <td className="py-2 pr-3">{g.label}</td>
                <td className="py-2 pr-3 text-right font-data">{g.refused}</td>
                <td className="py-2 pr-3 text-right font-data">{g.simulated}{g.open ? ` (${g.open} open)` : ""}</td>
                <td className="py-2 pr-3 text-right font-data">{g.wins} / {g.losses}</td>
                <td className={cn("py-2 pr-3 text-right font-data", g.total_r > 0 && "text-success", g.total_r < 0 && "text-badge-danger")}>
                  {g.simulated ? formatR(g.total_r) : "–"}
                </td>
                <td className="py-2">
                  <div className="flex flex-wrap gap-1">
                    {g.setup_keys.filter((k) => setupsByKey.has(k)).map((k) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => onOpen(k)}
                        className="rounded-control border border-border px-2 py-0.5 text-[length:var(--text-caption)] hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                      >
                        {setupsByKey.get(k)}
                      </button>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

/** Research -> Day review: every setup of one UTC day, what the bot did and what it would have done. */
export function DayReview({ initialDay }: { initialDay?: string }) {
  const [day, setDay] = useState(initialDay ?? todayUtc());
  const [filters, setFilters] = useState<DayReviewFilters>(ALL_FILTERS);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<Record<string, DayReviewFeedback | null>>({});
  const { isGuest } = useGuestSandbox();
  const loader = useCallback(() => researchDayReviewApi.get(day), [day]);
  const { data, loading, error, reload } = useAsyncData(loader, [loader]);

  const setups = useMemo(
    () => (data?.setups ?? []).map((s) => (s.key in feedback ? { ...s, feedback: feedback[s.key] } : s)),
    [data, feedback],
  );
  const coins = useMemo(() => coinsOf(setups), [setups]);
  const visible = useMemo(() => filterSetups(setups, filters), [setups, filters]);
  const byCoin = useMemo(() => {
    const groups = new Map<string, typeof visible>();
    for (const s of visible) groups.set(s.symbol, [...(groups.get(s.symbol) ?? []), s]);
    return groups;
  }, [visible]);
  const labels = useMemo(
    () => new Map(setups.map((s) => [s.key, `${s.symbol.replace(/USDT$/, "")} ${new Date(s.plan?.confirmed_at ?? s.observed_at).toISOString().slice(11, 16)}`])),
    [setups],
  );
  const open = setups.find((s) => s.key === openKey) ?? null;
  const shownDay = data?.day ?? day;
  const readOnly = isGuest || Boolean(data?.sample);

  return (
    <div className="space-y-4" data-testid="day-review">
      <Card>
        <CardContent className="space-y-3 pt-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1 text-[length:var(--text-caption)] text-text-muted">
              Day (UTC)
              <input
                type="date"
                value={data?.sample ? data.day : day}
                max={todayUtc()}
                onChange={(e) => {
                  if (e.target.value) {
                    setDay(e.target.value);
                    setOpenKey(null);
                    setFeedback({});
                  }
                }}
                className={SELECT}
              />
            </label>
            <label className="flex flex-col gap-1 text-[length:var(--text-caption)] text-text-muted">
              Coin
              <select className={SELECT} value={filters.coin} onChange={(e) => setFilters({ ...filters, coin: e.target.value })}>
                <option value="all">All coins</option>
                {coins.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-[length:var(--text-caption)] text-text-muted">
              Strategy
              <select
                className={SELECT}
                value={filters.family}
                onChange={(e) => setFilters({ ...filters, family: e.target.value as "all" | DayReviewFamily })}
              >
                <option value="all">All strategies</option>
                {(["nested", "d_line", "sfp"] as const).map((f) => (
                  <option key={f} value={f}>{FAMILY_LABEL[f]}</option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-[length:var(--text-caption)] text-text-muted">
              Outcome
              <select
                className={SELECT}
                value={filters.outcome}
                onChange={(e) => setFilters({ ...filters, outcome: e.target.value as "all" | DayReviewOutcome })}
              >
                <option value="all">All outcomes</option>
                {(["traded", "turned_down", "never_confirmed"] as const).map((o) => (
                  <option key={o} value={o}>{OUTCOME_LABEL[o]}</option>
                ))}
              </select>
            </label>
          </div>
          {data?.available ? (
            <p className="text-[length:var(--text-body)] font-medium" data-testid="day-review-summary">
              {summaryLine(visible)}
            </p>
          ) : null}
          {data?.available && data.summary?.truncated ? (
            <p
              className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-[length:var(--text-body)]"
              role="status"
              data-testid="day-review-truncated"
            >
              Showing the first {data.setups.length.toLocaleString("en-US")} setups of this day. The bot recorded more than{" "}
              {(data.summary.setup_row_limit ?? 4000).toLocaleString("en-US")} setup records, so the review covers only the
              earliest ones; the counts and the what-if table cover those setups only.
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-3 text-[length:var(--text-caption)] text-text-muted">
            {(["traded", "turned_down", "never_confirmed"] as const).map((o) => (
              <span key={o} className="inline-flex items-center gap-1.5"><OutcomeDot outcome={o} />{OUTCOME_LABEL[o]}</span>
            ))}
            {data?.sample ? <Badge variant="demo">Sample day with made-up data</Badge> : null}
          </div>
        </CardContent>
      </Card>

      {loading && !data ? <LoadingState label="Loading the day review…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
      {data && !data.available ? (
        <EmptyState
          title="This day has not been reviewed yet"
          description="The review is computed by the bot's worker after each UTC day closes and refreshed every hour for today."
        />
      ) : null}
      {data?.available && setups.length === 0 ? (
        <EmptyState title="No setups on this day" description="The bot recorded no setups for the coins it watches." />
      ) : null}
      {data?.available && setups.length > 0 && visible.length === 0 ? (
        <EmptyState title="No setups match these filters" />
      ) : null}

      {[...byCoin.entries()].map(([symbol, list]) => (
        <CoinDayChart key={`${shownDay}:${symbol}`} symbol={symbol} day={shownDay} setups={list} onOpen={setOpenKey} />
      ))}

      {data?.available && data.what_if.length ? (
        <WhatIfTable gates={data.what_if} onOpen={setOpenKey} setupsByKey={labels} />
      ) : null}

      {data?.available ? (
        <div className="space-y-1 text-[length:var(--text-caption)] text-text-muted">
          <p>
            Simulated results use the bot&apos;s own setups and Binance USD-M candles: a market entry at the open after
            the confirmation candle, stop checked before targets in each 5-minute candle. Fees and funding are ignored.
            Trades still open at the end of the data are marked at the last price.
          </p>
          {ladderText(data) ? <p>{ladderText(data)}</p> : null}
          <ChartsAttribution />
        </div>
      ) : null}

      <SetupPanel
        setup={open}
        day={shownDay}
        readOnly={readOnly}
        onClose={() => setOpenKey(null)}
        onFeedbackSaved={(key, value) => setFeedback((prev) => ({ ...prev, [key]: value }))}
      />
    </div>
  );
}
