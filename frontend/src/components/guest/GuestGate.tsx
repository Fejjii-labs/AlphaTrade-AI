"use client";

import type { ReactNode } from "react";

import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { GUEST_AGENT_OFF_MESSAGE, GUEST_AGENT_OFF_TITLE, GUEST_UNAVAILABLE_MESSAGE } from "@/lib/guest-sandbox";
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

/** Shown to guests in place of the agent's message box: the AI agent is off in the demo. */
export function GuestAgentOffNotice({ className }: { className?: string }) {
  return (
    <div
      role="status"
      data-testid="agent-guest-off-notice"
      className={cn("rounded-card border border-border-subtle bg-surface-1 p-4 text-sm", className)}
    >
      <p className="font-medium text-text-primary">{GUEST_AGENT_OFF_TITLE}</p>
      <p className="mt-1 text-text-secondary">{GUEST_AGENT_OFF_MESSAGE}</p>
    </div>
  );
}
