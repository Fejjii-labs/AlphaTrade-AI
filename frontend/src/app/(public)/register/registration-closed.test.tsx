import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "@/app/(public)/login/page";
import RegisterPage from "@/app/(public)/register/page";

const registrationStatus = vi.fn();
const register = vi.fn();

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    login: vi.fn(),
    register,
    completeTwoFactorLogin: vi.fn(),
    startGuestDemo: vi.fn(),
  }),
  getAuthErrorMessage: (error: unknown) => (error instanceof Error ? error.message : "failed"),
}));
vi.mock("@/lib/api", () => ({
  api: {
    auth: {
      registrationStatus: () => registrationStatus(),
      guestDemoStatus: () => Promise.resolve({ enabled: false, ttl_hours: 24, daily_message_limit: 10 }),
    },
  },
}));

/** Audit A1-01: the sign-up link and page follow the server's public registration flag. */
describe("registration closed", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("shows 'Registration is closed' and no form when the server says closed", async () => {
    registrationStatus.mockResolvedValue({ enabled: false });
    render(<RegisterPage />);
    expect(await screen.findByText("Registration is closed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
  });

  it("treats a failed status call as closed", async () => {
    registrationStatus.mockRejectedValue(new Error("network"));
    render(<RegisterPage />);
    expect(await screen.findByText("Registration is closed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
  });

  it("shows the form when registration is open", async () => {
    registrationStatus.mockResolvedValue({ enabled: true });
    render(<RegisterPage />);
    expect(await screen.findByRole("button", { name: "Create account" })).toBeInTheDocument();
    expect(screen.queryByText("Registration is closed")).not.toBeInTheDocument();
  });

  it("hides the Register link on the login page when closed", async () => {
    registrationStatus.mockResolvedValue({ enabled: false });
    render(<LoginPage />);
    await waitFor(() => expect(registrationStatus).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole("link", { name: "Register" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("shows the Register link on the login page when open", async () => {
    registrationStatus.mockResolvedValue({ enabled: true });
    render(<LoginPage />);
    expect(await screen.findByRole("link", { name: "Register" })).toHaveAttribute("href", "/register");
  });
});
