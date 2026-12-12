export { ThemeProvider, useTheme } from "./ThemeProvider";
export {
  THEME_PREFERENCES,
  isThemePreference,
  resolveTheme,
  type ResolvedTheme,
  type ThemePreference,
} from "./theme";

/** Mutation key of "save my theme", so AuthProvider does not overwrite a choice that is still being saved. */
export const THEME_MUTATION_KEY = ["save-theme"] as const;
