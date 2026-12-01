"use client";

import { Badge } from "@/components/ui/badge";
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
