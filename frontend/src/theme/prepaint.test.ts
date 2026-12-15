import { describe, expect, it } from "vitest";
import indexHtml from "../../index.html?raw";
import { THEME_COLOURS, THEME_STORAGE_KEY, resolveTheme, type ThemePreference } from "./theme";

/**
 * index.html carries a small inline script that sets the theme before first paint (so there is no
 * flash of the wrong theme). It cannot import src/theme/theme.ts, so these tests run the real script
 * against fakes and hold it to the same answers as resolveTheme.
 */
const script = inlineScript(indexHtml);

/**
 * The text of the first `<script>` with no attributes. It ends where a browser's tokenizer ends
 * script data: at the first `</script` (in any case) followed by whitespace, `/` or `>`. A regular
 * expression such as /<script>(.*?)<\/script>/ would miss end tags like `</script >`.
 */
function inlineScript(html: string): string {
  const lower = html.toLowerCase();
  const openTag = "<script>";
  const start = lower.indexOf(openTag);
  if (start === -1) return "";
  const from = start + openTag.length;
  for (let end = lower.indexOf("</script", from); end !== -1; end = lower.indexOf("</script", end + 1)) {
    const next = lower.charAt(end + "</script".length);
    if (next !== "" && "\t\n\f\r />".includes(next)) return html.slice(from, end);
  }
  return "";
}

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
  // Production serves index.html behind a CSP with no 'unsafe-inline' for scripts, so the inline script only
  // runs if its exact hash is allowed. Django works that hash out from the built index.html when it starts
  // (`apps/core/spa.py`; `test_spa.py` checks it against the committed file), so nothing is typed twice. What
  // that relies on, and this holds: the page has exactly one inline script (the one run above), and it is
  // this one. A second inline script would be blocked in production, so it must be a file instead.
  it("has exactly one inline script, which is the one these tests run", () => {
    const inline = [...indexHtml.matchAll(/<script(?![^>]*\ssrc=)([^>]*)>([\s\S]*?)<\/script>/g)];
    expect(inline).toHaveLength(1);
    expect(inline[0][1].trim()).toBe("");
    expect(inline[0][2]).toBe(script);
    expect(script.trim()).not.toBe("");
  });
});
