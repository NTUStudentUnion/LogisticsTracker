/**
 * Theme logic that needs no React: the preference a person chose, how it resolves to the theme that
 * is shown, and how the choice is mirrored in localStorage.
 *
 * The inline script in index.html repeats the small part of this that has to run before first paint
 * (read the mirror, resolve, set the class). src/theme/prepaint.test.ts keeps the two in step.
 */

export const THEME_PREFERENCES = ["system", "light", "dark"] as const;

/** What a person chose: follow the device, or force one theme. The same values the API stores. */
export type ThemePreference = (typeof THEME_PREFERENCES)[number];

/** What is actually shown. */
export type ResolvedTheme = "light" | "dark";

/** The localStorage key that mirrors the saved choice, so the first paint and the sign-in page agree. */
export const THEME_STORAGE_KEY = "logistics-tracker-theme";

/** The media query that tells us the device prefers a dark appearance. */
export const DARK_MEDIA_QUERY = "(prefers-color-scheme: dark)";

/**
 * The browser UI colour (the address bar on phones) in each theme. These match the `sidebar` token in
 * index.css, which is the colour of the mobile top bar; src/theme/theme.test.ts checks they agree.
 */
export const THEME_COLOURS: Record<ResolvedTheme, string> = {
  light: "#171b60",
  dark: "#121650",
};

export function isThemePreference(value: unknown): value is ThemePreference {
  return typeof value === "string" && (THEME_PREFERENCES as readonly string[]).includes(value);
}

/** Anything that is not a known preference (missing, corrupted, from a future version) means "system". */
export function parsePreference(value: unknown): ThemePreference {
  return isThemePreference(value) ? value : "system";
}

/** The theme to show for a preference. "System" follows the device; the other two ignore it. */
export function resolveTheme(preference: ThemePreference, systemPrefersDark: boolean): ResolvedTheme {
  if (preference === "system") return systemPrefersDark ? "dark" : "light";
  return preference;
}

type ReadableStorage = Pick<Storage, "getItem">;
type WritableStorage = Pick<Storage, "setItem">;

/** localStorage can be missing or throw (private browsing, blocked storage); the theme must never break. */
function defaultStorage(): Storage | undefined {
  try {
    return globalThis.localStorage;
  } catch {
    return undefined;
  }
}

export function readStoredPreference(
  storage: ReadableStorage | undefined = defaultStorage(),
): ThemePreference {
  try {
    return parsePreference(storage?.getItem(THEME_STORAGE_KEY));
  } catch {
    return "system";
  }
}

export function storePreference(
  preference: ThemePreference,
  storage: WritableStorage | undefined = defaultStorage(),
): void {
  try {
    storage?.setItem(THEME_STORAGE_KEY, preference);
  } catch {
    // The choice still applies for this visit and is saved on the account; only the mirror is lost.
  }
}
