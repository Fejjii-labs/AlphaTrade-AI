"use client";

import { useCallback } from "react";

import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { api } from "@/lib/api";
import type { LiveMirrorStatus } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import {
  ACCOUNT_VIEW_OPTIONS,
  type AccountView,
  JOURNAL_ACCOUNT_OPTIONS,
  type JournalAccount,
} from "@/lib/journal-account";

/** Small marker for a real-money trade. Never shown on demo or bot trades. */
export function RealMoneyBadge() {
  return (
    <Badge variant="danger" data-testid="real-money-badge">
      Real money
    </Badge>
  );
}

/** Small marker for a trade that lost its whole margin without being liquidated. */
export function FullMarginLossBadge() {
  return (
    <Badge variant="warning" data-testid="full-margin-loss-badge">
      Lost full margin
    </Badge>
  );
}

/** Small marker for a trade BloFin liquidated. */
export function LiquidatedBadge() {
  return (
    <Badge variant="danger" data-testid="liquidated-badge">
      Liquidated
    </Badge>
  );
}

/** Account choice for trade lists and stats. Defaults to the existing demo view. */
export function AccountPicker({
  value,
  onChange,
}: {
  value: JournalAccount;
  onChange: (next: JournalAccount) => void;
}) {
  return (
    <label className="inline-flex flex-wrap items-center gap-2 text-sm text-text-secondary">
      Account
      <select
        aria-label="Account"
        value={value}
        onChange={(event) => onChange(event.target.value as JournalAccount)}
        className="min-h-11 rounded-control border border-border bg-surface-1 px-2 text-sm text-text-primary"
      >
        {JOURNAL_ACCOUNT_OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

const STATUS_TEXT: Record<LiveMirrorStatus["state"], string> = {
  ok: "Last read finished",
  incomplete: "Last read finished, some trades are withheld until BloFin data allows verifying them",
  failed: "Last read failed. Figures may be out of date",
  page_cap: "Last read hit its page limit. Older trades may be missing",
  never: "No read recorded yet",
};

/** Last good / incomplete / failed state of the live mirror, for the Real money views. */
export function LiveMirrorStatusLine() {
  const load = useCallback(() => api.journal.liveMirrorStatus(), []);
  const { data, loading } = useAsyncData(load, [load]);
  if (loading) return <p role="status" className="text-sm text-text-muted">Checking the live mirror…</p>;
  if (!data) return <p role="status" className="text-sm text-text-muted">Live mirror status unavailable.</p>;
  const problem = data.state === "failed" || data.state === "page_cap";
  return (
    <p
      role="status"
      data-testid="live-mirror-status"
      data-state={data.state}
      className={problem ? "text-sm text-danger" : "text-sm text-text-secondary"}
    >
      Live mirror: {STATUS_TEXT[data.state]}
      {data.updated_at ? ` · ${formatDateTime(data.updated_at)}` : ""}
    </p>
  );
}

/** Demo · Bot · Real money tabs at the top of Dashboard and Trades. */
export function AccountTabs({
  value,
  onChange,
}: {
  value: AccountView | null;
  onChange: (next: AccountView) => void;
}) {
  // The demo has no live-money mirror, so its tabs stop at Demo and Bot.
  const { isGuest } = useGuestSandbox();
  const options = ACCOUNT_VIEW_OPTIONS.filter((option) => !isGuest || option.value !== "real_money");
  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="account-tabs">
      <SegmentedControl
        aria-label="Account"
        // Full width with equal segments on phones, like the Trades/Stats tabs below it.
        className="w-full sm:w-auto [&>button]:flex-1 sm:[&>button]:flex-none"
        value={(value ?? "") as AccountView}
        onChange={onChange}
        options={options.map((option) => ({
          ...option,
          tone: option.value === "real_money" ? "default" : "demo",
        }))}
      />
      {value === "real_money" ? <RealMoneyBadge /> : null}
    </div>
  );
}
