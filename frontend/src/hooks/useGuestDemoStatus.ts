"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import type { GuestDemoStatus } from "@/lib/api/types";
import { shouldShowGuestDemo } from "@/lib/guest-sandbox";

/**
 * Public "is the demo on" probe for the login page. Any failure (network, 404,
 * bad payload) reads as "off" so the button is simply hidden.
 */
export function useGuestDemoStatus(): { status: GuestDemoStatus | null; enabled: boolean } {
  const [status, setStatus] = useState<GuestDemoStatus | null>(null);
  useEffect(() => {
    let active = true;
    // Promise.resolve().then also turns a synchronous throw into "off".
    Promise.resolve()
      .then(() => api.auth.guestDemoStatus())
      .then((value) => {
        if (active) setStatus(value);
      })
      .catch(() => {
        if (active) setStatus(null);
      });
    return () => {
      active = false;
    };
  }, []);
  return { status, enabled: shouldShowGuestDemo(status) };
}
