import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import RouteError from "@/app/error";

import { RouteErrorFallback } from "./RouteErrorFallback";

describe("route error boundaries", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows a recovery message instead of a blank screen and retries the segment", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reset = vi.fn();
    render(<RouteError error={Object.assign(new Error("secret detail"), { digest: "abc123" })} reset={reset} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("Reference: abc123");
    expect(alert).not.toHaveTextContent("secret detail");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reset).toHaveBeenCalledTimes(1);
  });

  it("offers a full page reload", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, reload } });
    render(<RouteErrorFallback error={new Error("boom")} reset={vi.fn()} fullPage />);
    fireEvent.click(screen.getByRole("button", { name: "Reload page" }));
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
