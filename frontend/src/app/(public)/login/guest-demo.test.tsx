import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "@/app/(public)/login/page";
import { ApiError } from "@/lib/api/client";

const startGuestDemo = vi.fn();
const guestDemoStatus = vi.fn();

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ login: vi.fn(), completeTwoFactorLogin: vi.fn(), startGuestDemo }),
  getAuthErrorMessage: (error: unknown) => (error instanceof Error ? error.message : "failed"),
}));
vi.mock("@/lib/api", () => ({ api: { auth: { guestDemoStatus: () => guestDemoStatus() } } }));

const status = (enabled: boolean) => ({ enabled, ttl_hours: 24, daily_message_limit: 10 });

describe("login: Try the demo", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("shows the button and the sample-data note when the demo is enabled", async () => {
    guestDemoStatus.mockResolvedValue(status(true));
    render(<LoginPage />);
    expect(await screen.findByRole("button", { name: "Try the demo" })).toBeInTheDocument();
    expect(screen.getByText("Sample data only. Nothing is real.")).toBeInTheDocument();
  });

  it("hides the button when the demo is disabled", async () => {
    guestDemoStatus.mockResolvedValue(status(false));
    render(<LoginPage />);
    await waitFor(() => expect(guestDemoStatus).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole("button", { name: "Try the demo" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Sample data only/)).not.toBeInTheDocument();
  });

  it("hides the button when the status call fails", async () => {
    guestDemoStatus.mockRejectedValue(new ApiError("Not found", 404, null));
    render(<LoginPage />);
    await waitFor(() => expect(guestDemoStatus).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole("button", { name: "Try the demo" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("starts the demo on click", async () => {
    guestDemoStatus.mockResolvedValue(status(true));
    startGuestDemo.mockResolvedValue(undefined);
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Try the demo" }));
    await waitFor(() => expect(startGuestDemo).toHaveBeenCalledTimes(1));
  });

  it("shows the server's friendly message when the sandbox is full", async () => {
    guestDemoStatus.mockResolvedValue(status(true));
    startGuestDemo.mockRejectedValue(new ApiError("The demo is full right now. Try again soon.", 503, null));
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Try the demo" }));
    expect(await screen.findByText("The demo is full right now. Try again soon.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try the demo" })).not.toBeDisabled();
  });
});
