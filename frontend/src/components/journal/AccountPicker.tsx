"use client";

import { useCallback } from "react";

import { Badge } from "@/components/ui/badge";
import { useAsyncData } from "@/hooks/useAsyncData";
import { api } from "@/lib/api";
import type { LiveMirrorStatus } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import {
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
