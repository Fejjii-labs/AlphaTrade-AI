"use client";

import { AttentionCard } from "@/components/dashboard/AttentionCard";
import { NotificationSettingsPanel } from "@/components/NotificationSettingsPanel";
import { GuestUnavailable } from "@/components/guest/GuestGate";
import { TelegramSamplePreview } from "@/components/guest/TelegramSamplePreview";
import { SessionScoped } from "@/components/settings/SessionScoped";
import { PageHeader } from "@/components/ui/page-header";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { useWatcherMonitoring } from "@/hooks/useWatcherMonitoring";

export default function AlertsSettingsPage() {
  return (
    <SessionScoped>
      <AlertsSettings />
    </SessionScoped>
  );
}

function AlertsSettings() {
  const { isGuest } = useGuestSandbox();
  if (isGuest) {
    // Delivery (Telegram) and the market monitor reach outside the sandbox; the alert list does not.
    return (
      <div className="page-sections" data-testid="settings-alerts">
        <PageHeader title="Alerts" />
        <GuestUnavailable title="Telegram: Not connected" />
        <TelegramSamplePreview />
        <AttentionCard collapsible />
      </div>
    );
  }
  return <RealAlertsSettings />;
}

function RealAlertsSettings() {
  const monitoring = useWatcherMonitoring();
  return (
    <div className="page-sections" data-testid="settings-alerts">
      <PageHeader title="Alerts" />
      <NotificationSettingsPanel snapshot={monitoring.loading || monitoring.error ? null : monitoring.data} />
      <AttentionCard collapsible />
    </div>
  );
}
