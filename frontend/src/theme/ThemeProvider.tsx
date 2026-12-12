import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { applyTheme } from "./applyTheme";
import {
  DARK_MEDIA_QUERY,
  THEME_STORAGE_KEY,
  parsePreference,
  readStoredPreference,
  resolveTheme,
  storePreference,
  type ResolvedTheme,
  type ThemePreference,
} from "./theme";

interface ThemeValue {
  /** What the person chose: "system", "light" or "dark". */
  preference: ThemePreference;
  /** The theme being shown right now. */
  resolved: ResolvedTheme;
  /** What the device prefers, whatever the person chose. */
  systemTheme: ResolvedTheme;
  /** Apply a preference at once and mirror it in localStorage. Saving it to the account is the caller's job. */
  setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeValue | null>(null);

// The device's colour scheme, as an external store so the app follows it live: switching the
// operating system to dark at sunset re-themes an open tab without a reload.
let darkQuery: MediaQueryList | undefined;
const systemDark = () => (darkQuery ??= window.matchMedia(DARK_MEDIA_QUERY));
const subscribeToSystem = (onChange: () => void) => {
  const query = systemDark();
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
};
const systemPrefersDark = () => systemDark().matches;

/**
 * Owns the theme for the whole app. It sits above the router and the auth provider, so the sign-in
 * page, the loading screen and the error screens are themed too. The signed-in user's saved choice
 * is fed in by AuthProvider through `setPreference`.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPreferenceState] = useState<ThemePreference>(() => readStoredPreference());
  const prefersDark = useSyncExternalStore(subscribeToSystem, systemPrefersDark, () => false);
  const resolved = resolveTheme(preference, prefersDark);

  // Layout effect: the class changes before the browser paints. (On a normal load the inline script in
  // index.html has already set it, and this does nothing.)
  useLayoutEffect(() => {
    applyTheme(resolved);
  }, [resolved]);

  // Another tab changed the choice: follow it.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === THEME_STORAGE_KEY) setPreferenceState(parsePreference(event.newValue));
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const setPreference = useCallback((next: ThemePreference) => {
    storePreference(next);
    setPreferenceState(next);
  }, []);

  const value = useMemo<ThemeValue>(
    () => ({
      preference,
      resolved,
      systemTheme: prefersDark ? "dark" : "light",
      setPreference,
    }),
    [preference, resolved, prefersDark, setPreference],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error("useTheme must be used inside ThemeProvider");
  return value;
}
