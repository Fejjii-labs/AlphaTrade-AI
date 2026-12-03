"use client";

import type { ReactNode } from "react";

import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { GUEST_UNAVAILABLE_MESSAGE } from "@/lib/guest-sandbox";
import { cn } from "@/lib/utils";

/** Renders its children for real workspaces only. */
export function HideForGuest({ children }: { children: ReactNode }) {
  return useGuestSandbox().isGuest ? null : <>{children}</>;
}

/** Renders its children in the demo only. */
export function GuestOnly({ children }: { children: ReactNode }) {
  return useGuestSandbox().isGuest ? <>{children}</> : null;
}

/** Calm replacement for a panel that reaches outside the demo sandbox. */
export function GuestUnavailable({
  title,
  className,
}: {
  title?: string;
  className?: string;
}) {
  return (
    <div
      role="status"
      data-testid="guest-unavailable"
      className={cn(
        "rounded-card border border-dashed border-border bg-surface-1 p-4 text-sm text-text-muted",
        className,
      )}
    >
      {title ? <p className="font-medium text-text-secondary">{title}</p> : null}
      <p>{GUEST_UNAVAILABLE_MESSAGE}.</p>
    </div>
  );
}

/** Shows `children` for real workspaces and the calm "Not available in the demo" state for guests. */
export function UnavailableForGuest({ title, children }: { title?: string; children: ReactNode }) {
  return useGuestSandbox().isGuest ? <GuestUnavailable title={title} /> : <>{children}</>;
}
