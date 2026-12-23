"use client";

import { useEffect } from "react";

/**
 * Shared recovery screen for the App Router error boundaries (`error.tsx`,
 * `global-error.tsx`). Shows a plain message with "Try again" (re-renders the
 * failed segment) and "Reload page" instead of a blank screen, on phones too.
 */
export function RouteErrorFallback({
  error,
  reset,
  fullPage = false,
}: {
  error: Error & { digest?: string };
  reset: () => void;
  /** Rendered outside the root layout: fill the viewport itself. */
  fullPage?: boolean;
}) {
  useEffect(() => {
    // Keep the digest for support; never show the raw error text to the user.
    console.error("Route error boundary", error.digest ?? error.name);
  }, [error]);

  return (
    <div
      role="alert"
      data-testid="route-error"
      className={`flex ${fullPage ? "min-h-screen" : "min-h-[60vh]"} items-center justify-center px-4 py-10`}
    >
      <div className="w-full max-w-md rounded-card border border-danger-border bg-danger-muted px-6 py-8 text-center">
        <h1 className="text-section text-text-primary">Something went wrong</h1>
        <p className="mt-2 text-[length:var(--text-body)] leading-[1.55] text-text-secondary">
          This page could not be shown. Your data is safe. Try again, or reload the page if it keeps happening.
        </p>
        {error.digest ? (
          <p className="mt-2 text-[length:var(--text-caption)] text-text-muted">Reference: {error.digest}</p>
        ) : null}
        <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => reset()}
            className="inline-flex min-h-11 items-center justify-center rounded-control bg-accent-solid px-5 text-[0.8125rem] font-medium text-white hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
          >
            Try again
          </button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex min-h-11 items-center justify-center rounded-control border border-border bg-surface-1 px-5 text-[0.8125rem] font-medium text-text-primary hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
          >
            Reload page
          </button>
        </div>
      </div>
    </div>
  );
}
