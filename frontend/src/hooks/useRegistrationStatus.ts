"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api";

export type RegistrationState = "loading" | "open" | "closed";

/**
 * Public "is self-registration open" probe (audit A1-01). Any failure (network,
 * 404, bad payload) reads as "closed": the server refuses sign-ups anyway.
 */
export function useRegistrationStatus(): RegistrationState {
  const [state, setState] = useState<RegistrationState>("loading");
  useEffect(() => {
    let active = true;
    // Promise.resolve().then also turns a synchronous throw into "closed".
    Promise.resolve()
      .then(() => api.auth.registrationStatus())
      .then((value) => {
        if (active) setState(value?.enabled === true ? "open" : "closed");
      })
      .catch(() => {
        if (active) setState("closed");
      });
    return () => {
      active = false;
    };
  }, []);
  return state;
}
