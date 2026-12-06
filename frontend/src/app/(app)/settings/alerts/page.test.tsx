import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import AlertsSettingsPage from "./page";

const auth = vi.hoisted(() => ({ guest: false }));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: { id: "user-1" },
    organization: { id: "org-1", is_guest_sandbox: auth.guest, guest_expires_at: null },
  }),
}));
vi.mock("@/hooks/useWatcherMonitoring", () => ({
  useWatcherMonitoring: () => ({ loading: false, data: null }),
}));
vi.mock("@/components/NotificationSettingsPanel", () => ({
  NotificationSettingsPanel: () => <section data-testid="notification-settings" />,
}));
vi.mock("@/components/dashboard/AttentionCard", () => ({
  AttentionCard: ({ collapsible }: { collapsible?: boolean }) => (
    <section data-testid="dashboard-attention" data-collapsible={String(collapsible)} />
  ),
}));

afterEach(() => {
  cleanup();
  auth.guest = false;
});

describe("Settings > Alerts", () => {
  it("puts collapsible recent alerts below Telegram settings", () => {
    render(<AlertsSettingsPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Alerts" })).toBeInTheDocument();
    expect(screen.getByTestId("dashboard-attention")).toHaveAttribute("data-collapsible", "true");
    expect(screen.getByTestId("notification-settings").nextElementSibling).toBe(screen.getByTestId("dashboard-attention"));
  });

  it("shows the owner no Telegram sample", () => {
    render(<AlertsSettingsPage />);
    expect(screen.queryByTestId("telegram-sample-preview")).not.toBeInTheDocument();
  });

  it("shows a guest the sample Telegram trade messages, labelled as sample data", () => {
    auth.guest = true;
    render(<AlertsSettingsPage />);
    expect(screen.queryByTestId("notification-settings")).not.toBeInTheDocument();
    const preview = screen.getByTestId("telegram-sample-preview");
    expect(preview).toHaveTextContent("Sample data");
    expect(preview).toHaveTextContent("Nothing is sent from the demo");
    const messages = screen.getAllByTestId("telegram-sample-message");
    expect(messages).toHaveLength(7);
    expect(messages[0]).toHaveTextContent("Demo trade opened");
    expect(messages[1]).toHaveTextContent(/TP1 hit.*\+\$[0-9.]+ \(\+[0-9.]+R\)/);
    expect(messages[1]).toHaveTextContent("Stop moved to break-even");
    expect(messages[3]).toHaveTextContent("Stop moved");
    expect(messages[5]).toHaveTextContent("Runner closed at the trailing stop");
    expect(messages[6]).toHaveTextContent("Demo trade closed");
  });
});
