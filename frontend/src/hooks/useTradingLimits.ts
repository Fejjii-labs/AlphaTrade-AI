"use client";

import { useCallback } from "react";

import { useAsyncData } from "@/hooks/useAsyncData";
import { api } from "@/lib/api";
import type { TradingLimitsOverview } from "@/lib/api/types";

/**
 * GET /autonomous/limits: what the demo bot trades under, in percent of live
 * demo equity (sample data in a guest demo). A failed load gives `data: null`,
 * which callers show as "Unavailable"; it never falls back to a guessed figure.
 */
export function useTradingLimits(deps: unknown[] = []) {
  const loader = useCallback(
    async (): Promise<TradingLimitsOverview | null> =>
      Promise.resolve()
        .then(() => api.autonomous.limits())
        .catch(() => null),
    [],
  );
  const { data, loading, reload } = useAsyncData(loader, deps);
  return { data, loading, reload };
}
