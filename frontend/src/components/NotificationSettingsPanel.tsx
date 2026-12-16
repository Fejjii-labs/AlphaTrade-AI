"use client";

import { useCallback, useState } from "react";

import { SetupAlertsForm, Switch } from "@/components/settings/SetupAlertsForm";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { SettingsUnavailable } from "@/components/settings/SettingsReadout";
import { useAsyncData } from "@/hooks/useAsyncData";
import { api } from "@/lib/api";
import type {
  TelegramEnrollmentStartResponse,
  TelegramMessageSwitches,
  WatcherMonitoringSnapshot,
} from "@/lib/api/types";

/**
 * Demo trade pages (open, close, take-profit and stop updates), the daily summary, SFP
 * setup and loss review messages go out on the server's safety-alert path. Each has an
 * on/off switch (default on, except the optional daily loss review); the worker checks
 * it before queueing. Safety alerts have no switch.
 */
const SWITCHED: [keyof TelegramMessageSwitches, string, string][] = [
  ["trade_opened", "Trade opened", "Coin, direction, entry, stop and risk."],
  ["trade_closed", "Trade closed", "Result in dollars and R."],
  [
    "trade_updates",
    "Take-profit and stop updates",
    "Each take-profit fill and each stop move (break-even, trailing).",
  ],
  ["daily_summary", "Daily summary", "Yesterday's trades, plus a weekly and monthly review."],
  ["sfp_setup", "SFP setup messages", "A confirmed SFP setup and what the bot did with it."],
  [
    "weekly_loss_review",
    "Weekly loss review",
    "Sunday evening: why the week's losing and break-even bot trades did not pay.",
  ],
  [
    "daily_loss_review",
    "Daily loss review (optional)",
    "The same review for the day's losing trades, in the evening. Off until you turn it on.",
  ],
];
const ALL_ON: Required<TelegramMessageSwitches> = {
  trade_opened: true,
  trade_closed: true,
  trade_updates: true,
  daily_summary: true,
  sfp_setup: true,
  weekly_loss_review: true,
  daily_loss_review: false,
};

export function NotificationSettingsPanel({
  snapshot = null,
}: {
  snapshot?: WatcherMonitoringSnapshot | null;
}) {
  const [message, setMessage] = useState<string | null>(null);
  const [enrolling, setEnrolling] = useState(false);
  const [enrollment, setEnrollment] =
    useState<TelegramEnrollmentStartResponse | null>(null);
  const [enrollmentError, setEnrollmentError] = useState<string | null>(null);
  const loader = useCallback(() => api.notifications.preferences(), []);
  const statusLoader = useCallback(() => api.alerts.deliveryStatus(), []);
  const { data: prefs, loading, error, reload } = useAsyncData(loader, []);
  const delivery = useAsyncData(statusLoader, []);
  const telegram = delivery.data?.channel_statuses?.find(
    (channel) => channel.channel === "telegram",
  );

  const worker = snapshot?.worker_effective;
  const workerDeliveryEnabled = worker?.source === "worker" &&
    worker.health_state === "RUNNING" && !worker.stale &&
    (worker.automatic_telegram_delivery_enabled || worker.telegram_alerts_enabled ||
      (worker.telegram_paper_activation_armed && worker.telegram_interaction_enabled));
  const connected = workerDeliveryEnabled || telegram?.available === true;
  // Messages go to the server's bot and chat when both are set (boolean only).
  const serverChat = delivery.data?.telegram_server_chat_configured === true;
  // Local switch state after a toggle, tied to the preferences it was made on;
  // a fresh preferences read wins.
  const [changed, setChanged] = useState<{
    base: unknown;
    value: TelegramMessageSwitches;
  } | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const switches: TelegramMessageSwitches | null = !prefs
    ? null
    : changed && changed.base === prefs
      ? changed.value
      : { ...ALL_ON, ...prefs.message_switches };
  const policy =
    prefs?.telegram_policy?.schema_version === 2 ? prefs.telegram_policy : null;

  async function toggle(key: keyof TelegramMessageSwitches, on: boolean) {
    if (!switches) return;
    const previous = switches;
    const next = { ...switches, [key]: on };
    setChanged({ base: prefs, value: next });
    setSwitchError(null);
    setMessage(null);
    try {
      await api.notifications.updatePreferences({ message_switches: next });
      setMessage("Alert settings saved.");
    } catch {
      setChanged({ base: prefs, value: previous });
      setSwitchError("Your change could not be saved. Please try again.");
    }
  }

  async function startEnrollment() {
    setEnrolling(true);
    setEnrollment(null);
    setEnrollmentError(null);
    try {
      setEnrollment(await api.notifications.startTelegramEnrollment());
    } catch (err) {
      setEnrollmentError(
        err instanceof Error
          ? err.message
          : "Telegram enrollment could not be started.",
      );
    } finally {
      setEnrolling(false);
    }
  }

  return (
    <Card data-testid="notification-settings-panel">
      <CardContent className="space-y-5 pt-4 text-sm lg:pt-5">
        <section className="space-y-3" aria-labelledby="telegram-title">
          <div
            className="flex flex-wrap items-center gap-2"
            data-testid="settings-telegram-state"
          >
            <h3 id="telegram-title" className="font-medium text-text-primary">
              Telegram
            </h3>
            <StatusBadge
              label={
                connected
                  ? "Connected"
                  : serverChat
                    ? "Sending to your Telegram chat (server setting)"
                    : delivery.loading
                    ? "Checking…"
                    : delivery.error || !delivery.data
                      ? "Status unavailable"
                      : "Not connected"
              }
              tone={connected || serverChat ? "healthy" : "muted"}
            />
          </div>
          {delivery.error ? (
            <SettingsUnavailable
              label="Telegram status"
              loading={false}
              onRetry={() => void delivery.reload()}
            />
          ) : null}
          {connected || serverChat ? null : (
          <div className="space-y-2" data-testid="telegram-enrollment">
            <Button
              variant="secondary"
              disabled={enrolling}
              onClick={() => void startEnrollment()}
            >
              {enrolling
                ? "Starting enrollment…"
                : enrollment
                  ? "Get a new Telegram token"
                  : "Connect Telegram"}
            </Button>
            {enrollment ? (
              <div className="space-y-2">
                <p className="text-xs text-text-secondary">
                  Open your AlphaTrade bot in a private Telegram chat and send the
                  token below as the entire message, without a /start prefix.
                </p>
                <label
                  htmlFor="telegram-enrollment-token"
                  className="block text-xs text-text-secondary"
                >
                  One-time Telegram enrollment token
                </label>
                <input
                  id="telegram-enrollment-token"
                  className="w-full rounded border border-border bg-surface-0 px-2 py-1 font-mono text-text-primary"
                  value={enrollment.token}
                  readOnly
                  autoComplete="off"
                  onFocus={(event) => event.currentTarget.select()}
                />
                <p className="text-xs text-text-muted">
                  Expires:{" "}
                  <time dateTime={enrollment.expires_at}>
                    {new Date(enrollment.expires_at).toLocaleString()}
                  </time>
                  . Enrollment is pending; this token does not confirm a connection.
                </p>
              </div>
            ) : null}
            {enrollmentError ? (
              <p role="alert" className="text-xs text-text-secondary">
                {enrollmentError}
              </p>
            ) : null}
          </div>
          )}
        </section>

        <section
          className="space-y-2 border-t border-border-subtle pt-4"
          aria-labelledby="receive-title"
          data-testid="always-sent"
        >
          <h3 id="receive-title" className="font-medium text-text-primary">
            What you receive
          </h3>
          <ul className="divide-y divide-border-subtle">
            {SWITCHED.map(([key, label, detail]) => (
              <li key={key} className="flex items-start justify-between gap-4 py-2.5">
                <div className="space-y-0.5">
                  <p className="text-text-primary">{label}</p>
                  <p className="text-xs text-text-muted">{detail}</p>
                </div>
                <Switch
                  checked={switches?.[key] ?? ALL_ON[key]}
                  label={label}
                  disabled={!switches}
                  onChange={(on) => void toggle(key, on)}
                />
              </li>
            ))}
            <li className="flex items-start justify-between gap-4 py-2.5">
              <div className="space-y-0.5">
                <p className="text-text-primary">Safety alerts</p>
                <p className="text-xs text-text-muted">
                  Protects the account; cannot be turned off
                </p>
              </div>
              <StatusBadge label="Always on" tone="healthy" className="shrink-0" />
            </li>
          </ul>
          {switchError ? (
            <p role="alert" className="text-xs text-text-secondary">
              {switchError}
            </p>
          ) : null}
        </section>

        <div className="border-t border-border-subtle pt-4">
          {loading || error || !prefs ? (
            <SettingsUnavailable
              label="Alert settings"
              loading={loading}
              onRetry={() => void reload()}
            />
          ) : policy ? (
            <SetupAlertsForm
              key={JSON.stringify(prefs)}
              prefs={prefs}
              policy={policy}
              onSaved={async () => {
                await reload();
                setMessage("Alert settings saved.");
              }}
            />
          ) : (
            <p className="text-xs text-text-muted">
              Setup alert settings are not available right now.
            </p>
          )}
        </div>
        {message ? (
          <p role="status" className="text-xs text-text-secondary">
            {message}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}
