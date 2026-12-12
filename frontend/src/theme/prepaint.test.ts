import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import indexHtml from "../../index.html?raw";
import { THEME_COLOURS, THEME_STORAGE_KEY, resolveTheme, type ThemePreference } from "./theme";

/**
 * index.html carries a small inline script that sets the theme before first paint (so there is no
 * flash of the wrong theme). It cannot import src/theme/theme.ts, so these tests run the real script
 * against fakes and hold it to the same answers as resolveTheme.
 */
const script = indexHtml.match(/<script>([\s\S]*?)<\/script>/)?.[1] ?? "";

interface Page {
  stored?: string | null;
  storageThrows?: boolean;
  systemDark: boolean;
}

function run({ stored = null, storageThrows = false, systemDark }: Page) {
  const classes = new Set<string>();
  const meta = {
    content: "#171b60",
    setAttribute: (_name: string, value: string) => void (meta.content = value),
  };
  const root = { classList: { add: (name: string) => void classes.add(name) }, style: { colorScheme: "" } };
  const document = { documentElement: root, querySelector: () => meta };
  const localStorage = {
    getItem: (key: string) => {
      if (storageThrows) throw new Error("blocked");
      return key === THEME_STORAGE_KEY ? stored : null;
    },
  };
  const window = { matchMedia: (query: string) => ({ matches: query.includes("dark") && systemDark }) };
  new Function("document", "localStorage", "window", script)(document, localStorage, window);
  return { dark: classes.has("dark"), colorScheme: root.style.colorScheme, themeColour: meta.content };
}

describe("the pre-paint script in index.html", () => {
  it("exists", () => {
    expect(script).toContain("logistics-tracker-theme");
  });

  it("agrees with resolveTheme for every preference, with the device light or dark", () => {
    const preferences: (ThemePreference | null)[] = ["system", "light", "dark", null];
    for (const preference of preferences) {
      for (const systemDark of [false, true]) {
        const expected = resolveTheme(preference ?? "system", systemDark);
        const result = run({ stored: preference, systemDark });
        expect(result.dark, `${preference} / device dark: ${systemDark}`).toBe(expected === "dark");
        expect(result.colorScheme).toBe(expected);
        expect(result.themeColour).toBe(THEME_COLOURS[expected]);
      }
    }
  });

  it("follows the device when the stored value is unknown", () => {
    expect(run({ stored: "purple", systemDark: true }).dark).toBe(true);
    expect(run({ stored: "purple", systemDark: false }).dark).toBe(false);
  });

  it("follows the device when localStorage is blocked", () => {
    expect(run({ storageThrows: true, systemDark: true }).dark).toBe(true);
    expect(run({ storageThrows: true, systemDark: false }).dark).toBe(false);
  });
});

describe("the Content-Security-Policy", () => {
  const caddyfile = new URL("../../../deploy/Caddyfile", import.meta.url);

  // Production serves index.html behind a CSP with no 'unsafe-inline' for scripts, so the inline script
  // only runs if its exact hash is allowed. Skipped where deploy/ is not mounted (the frontend container).
  it.skipIf(!existsSync(caddyfile))("allows exactly this inline script, by hash", () => {
    const hash = createHash("sha256").update(script).digest("base64");
    expect(readFileSync(caddyfile, "utf8")).toContain(`script-src 'self' 'sha256-${hash}'`);
  });
});
