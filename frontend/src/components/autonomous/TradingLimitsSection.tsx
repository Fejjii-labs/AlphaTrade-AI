"use client";

import { useCallback, useEffect, useState } from "react";

import { ErrorState, LoadingState } from "@/components/states";
import { useAuth } from "@/contexts/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useTradingLimits } from "@/hooks/useTradingLimits";
import { api } from "@/lib/api";
import type { AutonomousTradingSettingsView, UserRiskSettings } from "@/lib/api/types";

import type { Bounds } from "./bounds";
import { TradingLimitsCard } from "./TradingLimitsCard";

type Props = {
  bot: AutonomousTradingSettingsView;
  onBotSaved: (view: AutonomousTradingSettingsView) => void;
};

/**
 * Loads the account limits and the server bounds, then shows the limits form.
 * `/risk` and `/strategies` link here as `/autonomous#limits`; the form mounts
 * after the data loads, so the hash is scrolled to once it is on screen.
 */
export function TradingLimitsSection({ bot, onBotSaved }: Props) {
  const { membershipRole } = useAuth();
  const loader = useCallback(async (): Promise<{ account: UserRiskSettings; bounds: Bounds }> => {
    const account = await api.risk.settings();
    // Bounds only add hints; the form still works without them.
    const bounds = await api.autonomous.bounds().catch(() => null);
    return { account, bounds };
  }, []);
  const { data, loading, error, reload } = useAsyncData(loader, []);
  // What the demo bot trades under. A failed load shows "Unavailable", never a guess.
  const limits = useTradingLimits();
  const [account, setAccount] = useState<UserRiskSettings | null>(null);
  useEffect(() => {
    if (data) setAccount(data.account);
  }, [data]);
  const ready = account !== null;
  useEffect(() => {
    if (ready && typeof window !== "undefined" && window.location.hash === "#limits") {
      document.getElementById("limits")?.scrollIntoView?.();
    }
  }, [ready]);

  if (loading && !account) return <LoadingState label="Loading trading limits…" />;
  if (error || !account) return <ErrorState message="Trading limits unavailable." onRetry={() => void reload()} />;
  const owner = membershipRole === "owner";
  return (
    <TradingLimitsCard
      bot={bot}
      account={account}
      owner={owner}
      ownerReason={owner ? null : `Owner only (your role: ${membershipRole ?? "unknown"})`}
      onBotSaved={onBotSaved}
      onAccountSaved={setAccount}
      bounds={data?.bounds ?? null}
      limits={limits.data}
      onLimitsChanged={() => void limits.reload()}
    />
  );
}
