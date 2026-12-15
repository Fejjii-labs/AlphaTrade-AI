"use client";

import { useCallback } from "react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { api } from "@/lib/api";
import type { LiveAccountBalance, LiveBalanceErrorToken } from "@/lib/api/types";
import { formatDateTime, formatMonetaryExact, formatMoneyExact } from "@/lib/format";

import { RealMoneyBadge } from "./AccountPicker";

const READ_ERROR_TEXT: Record<LiveBalanceErrorToken, string> = {
  key_refused: "the read-only key was refused",
  auth_rejected: "BloFin rejected the key",
  venue_unavailable: "BloFin was unavailable",
  unexpected_response: "BloFin's reply was not understood",
  read_error: "the read did not complete",
};

function Figure({ label, value, testId, tone }: { label: string; value: string; testId: string; tone?: string }) {
  return (
    <div className="space-y-0.5">
      <p className="text-caption text-text-muted">{label}</p>
      <p className={tone ? `font-data text-lg ${tone}` : "font-data text-lg"} data-testid={testId}>
        {value}
      </p>
    </div>
  );
}

function pnlTone(value: string | null | undefined): string | undefined {
  const numeric = value == null ? NaN : Number(value);
  if (!Number.isFinite(numeric) || numeric === 0) return undefined;
  return numeric > 0 ? "text-positive" : "text-negative";
}

function minutes(seconds: number): string {
  const value = Math.round(seconds / 60);
  return `${value} minute${value === 1 ? "" : "s"}`;
}

/** Why the figures are not current, or null when they are. */
function ReadWarning({ data }: { data: LiveAccountBalance }) {
  const failed = data.read_status === "failed";
  if (!failed && !data.stale) return null;
  const reason = data.last_error ? READ_ERROR_TEXT[data.last_error] : READ_ERROR_TEXT.read_error;
  return (
    <div role="alert" data-testid="real-money-account-warning" className="flex flex-wrap items-center gap-2 px-6 text-sm text-warning">
      {failed ? <Badge variant="warning">Last read failed</Badge> : null}
      {data.stale ? <Badge variant="warning">Stale</Badge> : null}
      <span>
        {failed ? `Last read failed${data.last_failure_at ? ` at ${formatDateTime(data.last_failure_at)}` : ""}: ${reason}. ` : ""}
        {data.stale ? `Figures are older than ${minutes(data.stale_after_seconds)}. ` : ""}
        {data.available ? "The figures below are the last good read, not the current balance." : ""}
      </span>
    </div>
  );
}

function headerText(data: LiveAccountBalance | null, loading: boolean, error: string | null): string {
  if (loading) return "Loading…";
  if (error || !data) return "";
  if (data.available && data.captured_at) {
    const current = !data.stale && data.read_status !== "failed";
    return `${current ? "As of" : "Last good read"} ${formatDateTime(data.captured_at)}`;
  }
  return data.read_status === "failed" ? "No balance read yet: the last read failed" : "No balance read yet";
}

/**
 * Balance and equity of the live BloFin account, as BloFin reported them on the last
 * good read-only cycle. A figure BloFin did not report shows "—", never zero. Figures
 * older than two journal intervals, or kept after a failed read, carry a warning and
 * are never labelled current.
 */
export function RealMoneyAccountCard({ compact = false }: { compact?: boolean }) {
  const load = useCallback(() => api.journal.liveAccount(), []);
  const { data, loading, error } = useAsyncData(load, [load]);
  const usdt = data?.balances.find((row) => row.asset === "USDT") ?? null;
  const current = Boolean(data && !data.stale && data.read_status !== "failed");
  return (
    <Card data-testid="real-money-account-card">
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2">
          <RealMoneyBadge />
          BloFin account
        </CardTitle>
        <p className="text-xs text-text-secondary" data-testid="real-money-account-as-of">
          {headerText(data, loading, error)}
        </p>
      </CardHeader>
      {!loading && error ? (
        <p role="alert" data-testid="real-money-account-error" className="px-6 pb-4 text-sm text-danger">
          Couldn&apos;t load the balance: {error}
        </p>
      ) : null}
      {data ? <ReadWarning data={data} /> : null}
      {data?.available ? (
        <CardContent
          data-testid="real-money-account-figures"
          data-current={current ? "true" : "false"}
          className={[
            compact ? "grid grid-cols-2 gap-3 sm:grid-cols-4" : "grid grid-cols-2 gap-3 lg:grid-cols-4",
            current ? "" : "opacity-60",
          ].join(" ").trim()}
        >
          <Figure label="Equity (USD)" value={formatMoneyExact(data.total_equity_usd)} testId="real-money-equity" />
          <Figure label="USDT balance" value={formatMoneyExact(usdt?.balance)} testId="real-money-balance" />
          <Figure label="Available" value={formatMoneyExact(usdt?.available)} testId="real-money-available" />
          <Figure
            label="Unrealized P&L"
            value={formatMonetaryExact(usdt?.unrealized_pnl)}
            tone={pnlTone(usdt?.unrealized_pnl)}
            testId="real-money-unrealized"
          />
        </CardContent>
      ) : null}
    </Card>
  );
}
