import { pathMatchesPrefix } from "@/lib/navigation/route-registry";

export type SettingsSection = {
  href: string;
  label: string;
  /** Extra Settings routes that belong to this section. */
  includes?: readonly string[];
  /** Reaches outside the demo sandbox (exchange, market watcher), so guests do not see it. */
  guestHidden?: boolean;
};

/** The four Settings tabs, in sub-nav order. */
export const SETTINGS_SECTIONS: readonly SettingsSection[] = [
  { href: "/settings", label: "Account" },
  { href: "/settings/exchange", label: "Exchange", guestHidden: true },
  { href: "/settings/alerts", label: "Alerts" },
  { href: "/settings/watcher", label: "Markets", guestHidden: true },
];

/** The Settings tabs a workspace may open; a demo sandbox skips the ones that reach outside it. */
export function settingsSectionsFor(isGuest: boolean): readonly SettingsSection[] {
  return isGuest ? SETTINGS_SECTIONS.filter((section) => !section.guestHidden) : SETTINGS_SECTIONS;
}

/** The section a Settings path belongs to, or null outside Settings. */
export function resolveSettingsSection(pathname: string): SettingsSection | null {
  return (
    SETTINGS_SECTIONS.find(
      (section) =>
        (section.href === "/settings"
          ? pathname === "/settings"
          : pathMatchesPrefix(pathname, section.href)) ||
        (section.includes ?? []).some((path) => pathMatchesPrefix(pathname, path)),
    ) ?? null
  );
}

/** Old in-page anchors on `/settings`, forwarded to their own section. */
export const SETTINGS_HASH_FORWARDS: Readonly<Record<string, string>> = {
  notifications: "/settings/alerts",
  markets: "/settings/watcher",
};
