import { describe, expect, it, vi } from "vitest";

vi.mock("next/font/google", () => ({
  JetBrains_Mono: () => ({ variable: "--font-mono" }),
}));

const { metadata, viewport } = await import("@/app/layout");

describe("root viewport metadata", () => {
  it("leaves browser pinch zoom unrestricted (FP2-114, WCAG 1.4.4)", () => {
    expect(viewport.width).toBe("device-width");
    expect(viewport.initialScale).toBe(1);
    expect(viewport.maximumScale).toBeUndefined();
    expect(viewport.userScalable).toBeUndefined();
  });

  it("enables iOS safe-area insets via viewport-fit=cover", () => {
    expect(viewport.viewportFit).toBe("cover");
  });

  it("uses the MindPillar-inspired theme color", () => {
    expect(viewport.themeColor).toBe("#07090f");
  });
});

describe("installable app (PWA)", () => {
  it("links the manifest and the iOS home-screen icon", async () => {
    const { readFileSync, existsSync } = await import("node:fs");
    const { join } = await import("node:path");
    expect(metadata.manifest).toBe("/manifest.json");
    expect(JSON.stringify(metadata.icons)).toContain("/apple-touch-icon.png");
    const publicDir = join(process.cwd(), "public");
    const manifest = JSON.parse(readFileSync(join(publicDir, "manifest.json"), "utf8"));
    expect(manifest.display).toBe("standalone");
    const sizes = manifest.icons.map((icon: { sizes: string; purpose: string }) => `${icon.sizes}:${icon.purpose}`);
    expect(sizes).toEqual(expect.arrayContaining(["192x192:any", "512x512:any", "512x512:maskable"]));
    for (const icon of manifest.icons) expect(existsSync(join(publicDir, icon.src))).toBe(true);
    expect(existsSync(join(publicDir, "apple-touch-icon.png"))).toBe(true);
  });
});
