"use client";

import { useCallback } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { tradingProfileApi } from "@/lib/api/trading-profile";
import { formatDate } from "@/lib/format";

const SFP_PREFIXES = ["SFP", "Rated", "Older"];

/** The figures the agent uses to challenge decisions, in plain words. Read-only. */
export function TradingProfilePanel() {
  const loader = useCallback(() => tradingProfileApi.get(), []);
  const { data, loading, error } = useAsyncData(loader, []);
  if (loading && !data) return <p role="status">Loading trading profile…</p>;
  if (error || !data) return <p role="alert">Trading profile unavailable.</p>;
  const sfp = data.lines.filter((line) => SFP_PREFIXES.some((prefix) => line.startsWith(prefix)));
  const trades = data.lines.filter((line) => !sfp.includes(line));
  return (
    <div className="space-y-4" data-testid="trading-profile">
      <p className="text-sm text-text-muted">
        Computed from your recorded calls and trades on {formatDate(data.generated_at)}. Every figure
        shows its sample size; below {data.min_sample} it says too few to judge. SFP outcomes come
        from the bot&apos;s demo trade when there is one, otherwise from a candle simulation. Nothing
        here changes a strategy or places an order.
      </p>
      <ProfileCard title="SFP: would you have taken it?" lines={sfp} />
      <ProfileCard title="Trades and reviews" lines={trades} />
      {data.lessons.length ? (
        <ProfileCard title="Accepted lessons" lines={data.lessons} />
      ) : null}
    </div>
  );
}

function ProfileCard({ title, lines }: { title: string; lines: string[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {lines.length ? null : <CardDescription>Nothing recorded yet.</CardDescription>}
      </CardHeader>
      {lines.length ? (
        <CardContent>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </CardContent>
      ) : null}
    </Card>
  );
}
