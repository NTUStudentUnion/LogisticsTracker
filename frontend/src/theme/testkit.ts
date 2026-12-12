/**
 * Test-only helpers: read the colour tokens straight out of index.css (so the tests check what ships,
 * not a copy) and do the WCAG 2.x contrast and CIE76 colour-difference maths. Not imported by the app.
 */
import { readFileSync } from "node:fs";

// Read from disk: Vitest turns a CSS import into an empty string, even with ?raw.
const indexCss = readFileSync(new URL("../index.css", import.meta.url), "utf8");

export type Tokens = Record<string, string>;

const withoutComments = indexCss.replace(/\/\*[\s\S]*?\*\//g, "");

function block(selector: RegExp): string {
  const match = withoutComments.match(selector);
  if (!match) throw new Error(`index.css has no block matching ${selector}`);
  return match[1];
}

/** `--color-name: #rrggbb;` declarations as name -> hex. Colours that are not plain hex are skipped. */
function hexTokens(body: string): Tokens {
  const tokens: Tokens = {};
  for (const [, name, hex] of body.matchAll(/--color-([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) {
    tokens[name] = hex.toLowerCase();
  }
  return tokens;
}

/** Every semantic token as the light theme defines it (the `@theme static` block). */
export const lightTokens: Tokens = hexTokens(block(/@theme static\s*\{([^}]*)\}/));

/** The name of every colour token, including the ones that are not plain hex (such as `scrim`). */
export const tokenNames = new Set(
  [...block(/@theme static\s*\{([^}]*)\}/).matchAll(/--color-([a-z0-9-]+)\s*:/g)].map((match) => match[1]),
);

/** Every semantic token as the dark theme sees it: the light value unless `.dark` overrides it. */
export const darkTokens: Tokens = { ...lightTokens, ...hexTokens(block(/\.dark\s*\{([^}]*)\}/)) };

export const THEMES = { light: lightTokens, dark: darkTokens } as const;

type Rgb = [number, number, number];

const channels = (hex: string): Rgb => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as Rgb;
const linear = (channel: number) => {
  const c = channel / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};

function luminance(hex: string): number {
  const [r, g, b] = channels(hex).map(linear);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio between two #rrggbb colours (1 to 21). */
export function contrastRatio(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

function lab(hex: string): Rgb {
  const [r, g, b] = channels(hex).map(linear);
  const x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047;
  const y = 0.2126729 * r + 0.7151522 * g + 0.072175 * b;
  const z = (0.0193339 * r + 0.119192 * g + 0.9503041 * b) / 1.08883;
  const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))];
}

/** How different two colours look (CIE76 delta E; about 2.3 is just noticeable, 10+ is clearly different). */
export function colourDifference(a: string, b: string): number {
  const [p, q] = [lab(a), lab(b)];
  return Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]);
}
