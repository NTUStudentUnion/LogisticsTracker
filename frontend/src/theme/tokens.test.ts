import { readdirSync, readFileSync } from "node:fs";
import { sep } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { tokenNames } from "./testkit";

/**
 * "Never hard-code a colour in a component." A hard-coded colour does not follow the theme, so it is
 * wrong in one of the two, and nobody has checked its contrast. Components use the semantic tokens in
 * index.css (bg-surface, text-ink-muted, border-line-strong, ...); frontend/AGENTS.md lists them.
 *
 * This scans every source file for the things that sneak colour in:
 *  - hex colours, `rgb()` and `hsl()`
 *  - `white` and `black` utilities (bg-white, text-white/70, border-black ...)
 *  - Tailwind palette shades (bg-blue-50, text-red-700 ...)
 *  - the brand palette names (text-primary-blue, border-secondary-coral ...) and the colour names the
 *    app used before the semantic tokens existed (text-ink-500, bg-page, ...). Those no longer exist, so
 *    Tailwind would quietly generate nothing for them and the element would lose its colour
 *  - a `dark:` variant that recolours something (use a token instead; `dark:hidden` for swapping a
 *    logo is fine)
 * It also checks that every token-family utility names a token that exists, and that index.css keeps
 * colour values inside its two token blocks.
 */
const SRC = fileURLToPath(new URL("..", import.meta.url));

const UTILITY =
  "(?:bg|text|border|ring|outline|fill|stroke|divide|accent|caret|decoration|shadow|from|via|to|placeholder)";
const PALETTE =
  "(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)";

const FORBIDDEN: { what: string; pattern: RegExp }[] = [
  { what: "a hex colour", pattern: /#[0-9a-fA-F]{3,8}\b/ },
  { what: "an rgb() or hsl() colour", pattern: /\b(?:rgba?|hsla?)\(/ },
  { what: "white or black", pattern: new RegExp(`\\b${UTILITY}-(?:white|black)\\b`) },
  { what: "a Tailwind palette shade", pattern: new RegExp(`\\b${UTILITY}-${PALETTE}-\\d{2,3}\\b`) },
  {
    what: "a brand palette name",
    pattern: new RegExp(`\\b${UTILITY}-(?:primary-(?:blue|red)|secondary-[a-z-]+|neutral-(?:dark|light))\\b`),
  },
  {
    what: "a colour name that no longer exists",
    pattern: new RegExp(`\\b${UTILITY}-(?:ink-(?:300|500)|page|blue-(?:50|100|200|700))\\b`),
  },
  { what: "a dark: colour variant", pattern: new RegExp(`\\bdark:${UTILITY}-`) },
];

function sourceFiles(): string[] {
  return readdirSync(SRC, { recursive: true, encoding: "utf8" })
    .filter((path) => /\.tsx?$/.test(path))
    .map((path) => path.split(sep).join("/"))
    .filter(
      (path) =>
        !path.startsWith("api/") && // generated
        !path.startsWith("theme/") && // defines the theme, and these tests quote what they ban
        !path.endsWith(".test.ts") &&
        !path.endsWith(".test.tsx"),
    );
}

function violations(path: string): string[] {
  const found: string[] = [];
  readFileSync(SRC + path, "utf8")
    .split("\n")
    .forEach((text, index) => {
      if (/^\s*(?:\/\/|\/\*|\*)/.test(text)) return; // comments may talk about colours
      for (const { what, pattern } of FORBIDDEN) {
        const match = text.match(pattern);
        const report = match && `${path}:${index + 1} ${what}: ${match[0]}`;
        // bg-blue-50 is both a palette shade and one of the old names: say it once.
        if (
          report &&
          !found.some((line) => line.endsWith(`: ${match[0]}`) && line.startsWith(`${path}:${index + 1} `))
        ) {
          found.push(report);
        }
      }
    });
  return found;
}

describe("no hard-coded colours in components", () => {
  const files = sourceFiles();

  it("finds the source files it is meant to check", () => {
    expect(files).toContain("components/ui.tsx");
    expect(files).toContain("layout/AppShell.tsx");
  });

  it("uses only semantic tokens", () => {
    expect(files.flatMap(violations)).toEqual([]);
  });

  it("only names colour tokens that exist", () => {
    // Tailwind generates nothing for `text-ink-mutd`, so a typo would not fail anywhere: the element
    // would just lose its colour in both themes. Check every token-family utility against index.css.
    const family = "(?:canvas|surface|line|ink|brand|accent|danger|tone|sidebar|meter|focus|on|scrim)";
    const pattern = new RegExp(`(?<![\\w-])${UTILITY}-(${family}[a-z0-9-]*)(?:/\\d+)?(?![\\w-])`, "g");
    const unknown = files.flatMap((path) =>
      readFileSync(SRC + path, "utf8")
        .split("\n")
        .flatMap((text, index) =>
          /^\s*(?:\/\/|\/\*|\*)/.test(text)
            ? []
            : [...text.matchAll(pattern)]
                .filter((match) => !tokenNames.has(match[1]))
                .map((match) => `${path}:${index + 1} ${match[0]}`),
        ),
    );
    expect(unknown).toEqual([]);
  });

  it("keeps colour values in index.css inside the token blocks", () => {
    // The base and component rules (.page-title, focus ring, ...) must read var(--color-*) too, or they
    // would stay one colour in both themes. The two token blocks are the only place a value may live.
    const rules = readFileSync(SRC + "index.css", "utf8")
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/@theme static\s*\{[^}]*\}/, "")
      .replace(/\.dark\s*\{[^}]*\}/, "");
    const literals = rules.match(/#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\([^)]*\)/g);
    expect(literals).toBeNull();
  });
});

describe("the keyboard focus ring stays visible", () => {
  it("never switches the outline off", () => {
    // index.css draws a 2px `focus` ring on every :focus-visible element, held to 3:1 on every surface by
    // contrast.test.ts. `outline-none` removes it, and a hover tint is no replacement: surface-hover on
    // surface-raised is about 1.2:1, far below what WCAG 2.4.7 and 1.4.11 need. If the ring would be
    // clipped or sit awkwardly, move it (`focus-visible:-outline-offset-2` draws it inside the element).
    const found = sourceFiles().flatMap((path) =>
      readFileSync(SRC + path, "utf8")
        .split("\n")
        .flatMap((text, index) => {
          if (/^\s*(?:\/\/|\/\*|\*)/.test(text)) return [];
          const match = text.match(/(?<![\w-])outline-(?:none|hidden)(?![\w-])/);
          return match ? [`${path}:${index + 1} ${match[0]}`] : [];
        }),
    );
    expect(found).toEqual([]);
  });
});
