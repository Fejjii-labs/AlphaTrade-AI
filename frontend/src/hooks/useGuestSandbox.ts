"use client";

import { useMemo } from "react";

import { useAuth } from "@/contexts/AuthContext";
import { guestState, NOT_GUEST, type GuestState } from "@/lib/guest-sandbox";

/**
 * Whether the signed-in workspace is a "Try the demo" guest sandbox. Outside an
 * AuthProvider (isolated component renders) it reports "not a guest".
 */
export function useGuestSandbox(): GuestState {
  let organization: ReturnType<typeof useAuth>["organization"] | undefined;
  try {
    // useAuth always runs the same single hook; it only throws when no provider exists.
    // eslint-disable-next-line react-hooks/rules-of-hooks
    organization = useAuth().organization;
  } catch {
    organization = undefined;
  }
  const flag = organization?.is_guest_sandbox === true;
  const expiresAt = organization?.guest_expires_at ?? null;
  return useMemo(() => (flag ? guestState({ is_guest_sandbox: true, guest_expires_at: expiresAt }) : NOT_GUEST), [flag, expiresAt]);
}
