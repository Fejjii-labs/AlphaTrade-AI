"use client";

import { Info } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

/**
 * Small "i" button with a one-line explanation. Opens on tap, click or Enter (touch
 * screens have no hover) and on mouse hover; Escape, leaving the button or a tap
 * elsewhere closes it.
 */
const TIP_WIDTH = 224;

export function InfoTip({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  const [open, setOpen] = React.useState(false);
  const id = React.useId();
  const ref = React.useRef<HTMLSpanElement>(null);
  const hovered = React.useRef(false);
  // Open towards the left when the tip would run past the right edge of the screen.
  const [alignRight, setAlignRight] = React.useState(false);
  const place = () => {
    const left = ref.current?.getBoundingClientRect().left ?? 0;
    setAlignRight(left + TIP_WIDTH + 16 > window.innerWidth);
  };

  React.useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);

  return (
    <span
      ref={ref}
      className={cn("relative inline-flex", className)}
      onPointerEnter={(event) => {
        if (event.pointerType !== "mouse") return;
        hovered.current = true;
        place();
        setOpen(true);
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "mouse") return;
        hovered.current = false;
        setOpen(false);
      }}
    >
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        onClick={() => {
          place();
          setOpen((value) => hovered.current || !value);
        }}
        onBlur={() => setOpen(false)}
        onKeyDown={(event) => {
          if (event.key === "Escape") setOpen(false);
        }}
        className="-m-2 inline-flex h-8 w-8 items-center justify-center rounded-full text-text-muted hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
      >
        <Info className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {open ? (
        <span
          id={id}
          role="tooltip"
          style={{ width: TIP_WIDTH }}
          className={cn(
            "absolute top-full z-50 mt-1 rounded-control border border-border bg-surface-2 px-2.5 py-2 text-caption font-normal text-text-primary shadow-elevation2",
            alignRight ? "right-0" : "left-0",
          )}
        >
          {children}
        </span>
      ) : null}
    </span>
  );
}
