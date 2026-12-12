import { describe, expect, it, vi } from "vitest";
import { applyTheme } from "./applyTheme";
import {
  THEME_COLOURS,
  THEME_STORAGE_KEY,
  isThemePreference,
  parsePreference,
  readStoredPreference,
  resolveTheme,
  storePreference,
} from "./theme";
import { THEMES } from "./testkit";

describe("resolveTheme", () => {
  it("follows the device when the preference is system", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
  });

  it("ignores the device when a theme is chosen", () => {
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("light", false)).toBe("light");
    expect(resolveTheme("dark", true)).toBe("dark");
    expect(resolveTheme("dark", false)).toBe("dark");
  });
});

describe("parsePreference", () => {
  it("accepts the three known values", () => {
    for (const value of ["system", "light", "dark"]) {
      expect(isThemePreference(value)).toBe(true);
      expect(parsePreference(value)).toBe(value);
    }
  });

  it("treats anything else as system", () => {
    for (const value of [null, undefined, "", "Dark", "auto", 1, {}]) {
      expect(isThemePreference(value)).toBe(false);
      expect(parsePreference(value)).toBe("system");
    }
  });
});

describe("the localStorage mirror", () => {
  const fakeStorage = (initial: Record<string, string> = {}) => {
    const data = { ...initial };
    return {
      data,
      getItem: (key: string) => data[key] ?? null,
      setItem: (key: string, value: string) => void (data[key] = value),
    };
  };

  it("reads back what was stored", () => {
    const storage = fakeStorage();
    storePreference("dark", storage);
    expect(storage.data[THEME_STORAGE_KEY]).toBe("dark");
    expect(readStoredPreference(storage)).toBe("dark");
  });

  it("defaults to system when nothing, or something unknown, is stored", () => {
    expect(readStoredPreference(fakeStorage())).toBe("system");
    expect(readStoredPreference(fakeStorage({ [THEME_STORAGE_KEY]: "purple" }))).toBe("system");
  });

  it("never throws when storage is unavailable", () => {
    const broken = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
    };
    expect(readStoredPreference(broken)).toBe("system");
    expect(() => storePreference("light", broken)).not.toThrow();
    expect(readStoredPreference(undefined)).toBe("system");
  });
});

describe("the browser theme colour", () => {
  it("is the sidebar colour of each theme, which is what the mobile top bar shows", () => {
    expect(THEME_COLOURS.light).toBe(THEMES.light.sidebar);
    expect(THEME_COLOURS.dark).toBe(THEMES.dark.sidebar);
  });
});

describe("applyTheme", () => {
  const fakePage = (startDark = false) => {
    const classes = new Set<string>(startDark ? ["dark"] : []);
    const root = {
      classList: {
        contains: (name: string) => classes.has(name),
        add: (name: string) => void classes.add(name),
        remove: (name: string) => void classes.delete(name),
        toggle: (name: string, force: boolean) => void (force ? classes.add(name) : classes.delete(name)),
      },
      style: { colorScheme: "" },
    };
    const meta = { content: "", setAttribute: (_name: string, value: string) => void (meta.content = value) };
    const doc = {
      defaultView: { getComputedStyle: () => ({ color: "" }) },
      querySelector: (selector: string) => (selector.includes("theme-color") ? meta : null),
    };
    return { classes, root, meta, doc };
  };

  it("switches to dark: class, color-scheme and browser colour", () => {
    const { classes, root, meta, doc } = fakePage();
    applyTheme("dark", root as unknown as HTMLElement, doc as unknown as Document);
    expect(classes.has("dark")).toBe(true);
    expect(root.style.colorScheme).toBe("dark");
    expect(meta.content).toBe(THEME_COLOURS.dark);
  });

  it("switches back to light", () => {
    const { classes, root, meta, doc } = fakePage(true);
    applyTheme("light", root as unknown as HTMLElement, doc as unknown as Document);
    expect(classes.has("dark")).toBe(false);
    expect(root.style.colorScheme).toBe("light");
    expect(meta.content).toBe(THEME_COLOURS.light);
  });

  it("holds transitions off while the theme flips, then restores them", () => {
    vi.useFakeTimers();
    try {
      const { classes, root, doc } = fakePage();
      applyTheme("dark", root as unknown as HTMLElement, doc as unknown as Document);
      expect(classes.has("theme-switching")).toBe(true);
      vi.runAllTimers();
      expect(classes.has("theme-switching")).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not suppress transitions when nothing changes", () => {
    const { classes, root, doc } = fakePage(true);
    applyTheme("dark", root as unknown as HTMLElement, doc as unknown as Document);
    expect(classes.has("theme-switching")).toBe(false);
  });
});
