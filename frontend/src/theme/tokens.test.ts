import { readdirSync, readFileSync } from "node:fs";
import { sep } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * "Never hard-code a colour in a component." A hard-coded colour does not follow the theme, so it is
 * wrong in one of the two, and nobody has checked its contrast. Components use the semantic tokens in
 * index.css (bg-surface, text-ink-muted, border-line-strong, ...); AGENTS.md section 8 lists them.
 *
 * This scans every source file for the things that sneak colour in:
 *  - hex colours, `rgb()` and `hsl()`
 *  - `white` and `black` utilities (bg-white, text-white/70, border-black ...)
 *  - Tailwind palette shades (bg-blue-50, text-red-700 ...)
 *  - the brand palette names (text-primary-blue, border-secondary-coral ...) and the deprecated aliases
 *    kept in index.css for screens that have not moved yet (text-ink-500, bg-page, ...)
 *  - a `dark:` variant that recolours something (use a token instead; `dark:hidden` for swapping a
 *    logo is fine)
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
    what: "a deprecated colour alias",
    pattern: new RegExp(`\\b${UTILITY}-(?:ink-(?:300|500)|page|blue-(?:50|100|200|700))\\b`),
  },
  { what: "a dark: colour variant", pattern: new RegExp(`\\bdark:${UTILITY}-`) },
];

/**
 * Screens that still use the old colour names and have not been moved onto the tokens yet. They stay
 * legible in both themes through the deprecated aliases in index.css. Remove a file from this list as
 * soon as it is migrated (the second test fails if you forget), and delete the list when it is empty.
 */
const NOT_YET_MIGRATED: string[] = [
  "pages/DashboardPage.tsx",
  "pages/admin/AuditPage.tsx",
  "pages/admin/EmailsPage.tsx",
  "pages/admin/ListsPage.tsx",
  "pages/admin/RolesPage.tsx",
  "pages/admin/UsersPage.tsx",
  "pages/inventory/InventoryPage.tsx",
  "pages/loans/LinesEditor.tsx",
  "pages/loans/LoanDetailPage.tsx",
  "pages/loans/LoanDialogs.tsx",
  "pages/loans/LoansPage.tsx",
  "pages/settings/NotificationsPage.tsx",
  "pages/settings/ProfilePage.tsx",
  "pages/storage/StorageDetailPage.tsx",
  "pages/storage/StorageFormPage.tsx",
  "pages/storage/StoragePage.tsx",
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
        // bg-blue-50 is both a palette shade and a deprecated alias: say it once.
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

  it("uses only semantic tokens, outside the screens still to be migrated", () => {
    const found = files.filter((path) => !NOT_YET_MIGRATED.includes(path)).flatMap(violations);
    expect(found).toEqual([]);
  });

  it("does not list a screen that is already clean", () => {
    const clean = NOT_YET_MIGRATED.filter((path) => violations(path).length === 0);
    expect(clean).toEqual([]);
  });
});
