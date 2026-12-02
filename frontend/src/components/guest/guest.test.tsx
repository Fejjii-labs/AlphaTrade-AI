import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GuestDemoBanner } from "@/components/guest/GuestDemoBanner";
import { GuestOnly, HideForGuest, UnavailableForGuest } from "@/components/guest/GuestGate";
import { AccountTabs } from "@/components/journal/AccountPicker";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";

const logout = vi.fn();
const auth: { organization: Record<string, unknown> | null } = { organization: null };

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ organization: auth.organization, logout }),
}));

const NOW = Date.parse("2026-12-02T12:00:00Z");
const guest = (minutes: number) => ({
  id: "org",
  is_guest_sandbox: true,
  guest_expires_at: new Date(NOW + minutes * 60_000).toISOString(),
});

describe("guest sandbox UI", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    vi.clearAllMocks();
    auth.organization = null;
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("useGuestSandbox reports guest state", () => {
    function Probe() {
      const { isGuest, expiresAt } = useGuestSandbox();
      return <p data-testid="probe">{isGuest ? `guest ${expiresAt}` : "real"}</p>;
    }
    const { rerender } = render(<Probe />);
    expect(screen.getByTestId("probe")).toHaveTextContent("real");
    auth.organization = { id: "org", is_guest_sandbox: false };
    rerender(<Probe />);
    expect(screen.getByTestId("probe")).toHaveTextContent("real");
    auth.organization = guest(60);
    rerender(<Probe />);
    expect(screen.getByTestId("probe")).toHaveTextContent("guest 2026-12-02T13:00:00.000Z");
  });

  it("gates children by guest state", () => {
    auth.organization = { id: "org", is_guest_sandbox: false };
    const { rerender } = render(
      <>
        <HideForGuest><span>real-only</span></HideForGuest>
        <GuestOnly><span>guest-only</span></GuestOnly>
        <UnavailableForGuest title="BloFin"><span>connect panel</span></UnavailableForGuest>
      </>,
    );
    expect(screen.getByText("real-only")).toBeInTheDocument();
    expect(screen.queryByText("guest-only")).not.toBeInTheDocument();
    expect(screen.getByText("connect panel")).toBeInTheDocument();
    auth.organization = guest(60);
    rerender(
      <>
        <HideForGuest><span>real-only</span></HideForGuest>
        <GuestOnly><span>guest-only</span></GuestOnly>
        <UnavailableForGuest title="BloFin"><span>connect panel</span></UnavailableForGuest>
      </>,
    );
    expect(screen.queryByText("real-only")).not.toBeInTheDocument();
    expect(screen.getByText("guest-only")).toBeInTheDocument();
    expect(screen.queryByText("connect panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("guest-unavailable")).toHaveTextContent("Not available in the demo");
  });

  it("banner is not rendered for real workspaces", () => {
    auth.organization = { id: "org", is_guest_sandbox: false };
    render(<GuestDemoBanner />);
    expect(screen.queryByTestId("guest-demo-banner")).not.toBeInTheDocument();
  });

  it("banner is not rendered signed out", () => {
    render(<GuestDemoBanner />);
    expect(screen.queryByTestId("guest-demo-banner")).not.toBeInTheDocument();
  });

  it("banner counts down each minute and switches to minutes under an hour", () => {
    auth.organization = guest(62);
    render(<GuestDemoBanner />);
    expect(screen.getByTestId("guest-demo-banner")).toHaveTextContent("Demo mode: sample data, resets in 1 h 2 min");
    act(() => {
      vi.advanceTimersByTime(3 * 60_000);
    });
    expect(screen.getByTestId("guest-demo-banner")).toHaveTextContent("resets in 59 min");
  });

  it("banner shows the expired state and Leave demo logs out", () => {
    auth.organization = guest(1);
    render(<GuestDemoBanner />);
    expect(screen.getByTestId("guest-demo-banner")).toHaveAttribute("data-expired", "false");
    act(() => {
      vi.advanceTimersByTime(2 * 60_000);
    });
    const banner = screen.getByTestId("guest-demo-banner");
    expect(banner).toHaveAttribute("data-expired", "true");
    expect(banner).toHaveTextContent(/expired.*new demo/i);
    fireEvent.click(screen.getByRole("button", { name: "Leave demo" }));
    expect(logout).toHaveBeenCalledTimes(1);
  });

  it("account tabs drop Real money for a guest", () => {
    auth.organization = { id: "org", is_guest_sandbox: false };
    const { rerender } = render(<AccountTabs value="bot" onChange={() => undefined} />);
    expect(screen.getByText("Real money")).toBeInTheDocument();
    auth.organization = guest(60);
    rerender(<AccountTabs value="bot" onChange={() => undefined} />);
    expect(screen.queryByText("Real money")).not.toBeInTheDocument();
    expect(screen.getByText("Bot")).toBeInTheDocument();
  });
});
