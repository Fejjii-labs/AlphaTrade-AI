"use client";

import { useCallback } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { api } from "@/lib/api";
import { formatDateTime, formatMonetary, formatMoney } from "@/lib/format";

import { RealMoneyBadge } from "./AccountPicker";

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

/**
 * Balance and equity of the live BloFin account, as BloFin reported them on the last
 * read-only cycle. A figure BloFin did not report shows "—", never zero.
 */
export function RealMoneyAccountCard({ compact = false }: { compact?: boolean }) {
  const load = useCallback(() => api.journal.liveAccount(), []);
  const { data, loading } = useAsyncData(load, [load]);
  const usdt = data?.balances.find((row) => row.asset === "USDT") ?? null;
  return (
    <Card data-testid="real-money-account-card">
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2">
          <RealMoneyBadge />
          BloFin account
        </CardTitle>
        <p className="text-xs text-text-secondary" data-testid="real-money-account-as-of">
          {loading
            ? "Loading…"
            : data?.available && data.captured_at
              ? `As of ${formatDateTime(data.captured_at)}`
              : "No balance read yet"}
        </p>
      </CardHeader>
      {data?.available ? (
        <CardContent className={compact ? "grid grid-cols-2 gap-3 sm:grid-cols-4" : "grid grid-cols-2 gap-3 lg:grid-cols-4"}>
          <Figure label="Equity (USD)" value={formatMoney(data.total_equity_usd)} testId="real-money-equity" />
          <Figure label="USDT balance" value={formatMoney(usdt?.balance)} testId="real-money-balance" />
          <Figure label="Available" value={formatMoney(usdt?.available)} testId="real-money-available" />
          <Figure
            label="Unrealized P&L"
            value={formatMonetary(usdt?.unrealized_pnl)}
            tone={pnlTone(usdt?.unrealized_pnl)}
            testId="real-money-unrealized"
          />
        </CardContent>
      ) : null}
    </Card>
  );
}
