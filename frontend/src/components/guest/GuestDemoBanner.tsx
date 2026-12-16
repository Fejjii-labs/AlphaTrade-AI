"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/AuthContext";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { guestBannerCopy } from "@/lib/guest-sandbox";
import { cn } from "@/lib/utils";

const TICK_MS = 60_000;

/** Thin strip across the app while the workspace is a demo sandbox. Nothing for real users. */
export function GuestDemoBanner() {
  const { isGuest, expiresAt } = useGuestSandbox();
  const { logout } = useAuth();
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!isGuest) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, [isGuest, expiresAt]);

  if (!isGuest) return null;
  const copy = guestBannerCopy(expiresAt, now);
  return (
    <div
      role="status"
      data-testid="guest-demo-banner"
      data-expired={copy.expired ? "true" : "false"}
      className={cn(
        "flex min-w-0 items-center gap-2 border-b px-gutter py-1.5 text-caption lg:px-gutter-lg",
        copy.expired
          ? "border-warning-border bg-warning-muted text-warning"
          : "border-accent-border bg-accent-muted text-text-primary",
      )}
    >
      <p className="min-w-0 flex-1 break-words">{copy.text}</p>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-9 shrink-0 px-3"
        onClick={() => void logout()}
      >
        Leave demo
      </Button>
    </div>
  );
}
