import { describe, expect, it } from "vitest";
import { THEMES, colourDifference, contrastRatio, type Tokens } from "./testkit";

/**
 * WCAG 2.2 AA for every pair of semantic tokens that is ever drawn together, in both themes:
 * 4.5:1 for text, 3:1 for the outline of a control, an icon, a stroke or a focus ring.
 * When you add a token that sits on a surface, add its pair here.
 */
const TEXT = 4.5;
const GRAPHIC = 3;

const SURFACES = ["canvas", "surface", "surface-raised", "surface-sunken", "surface-hover"];
const FLOORS = ["canvas", "surface", "surface-raised"]; // where filled buttons and toasts sit
const TONES = ["neutral", "blue", "yellow", "sky", "teal", "red", "coral"];
const SIDEBAR = ["sidebar", "sidebar-hover", "sidebar-active"];

interface Pair {
  fg: string;
  bg: string;
  min: number;
  what: string;
}

const pairs: Pair[] = [];
const need = (fg: string, bgs: string[], min: number, what: string) => {
  for (const bg of bgs) pairs.push({ fg, bg, min, what });
};

// Text on every surface it can land on.
need("ink", SURFACES, TEXT, "body text");
need("ink-muted", SURFACES, TEXT, "secondary text, table headers, tab labels, count chips");
need("ink-subtle", ["canvas", "surface", "surface-raised", "surface-sunken"], TEXT, "placeholder text");
need("brand", SURFACES, TEXT, "headings, links, ghost buttons");
need("danger", [...SURFACES, "danger-tint"], TEXT, "error and required-field text");
need("ink", ["danger-tint"], TEXT, "body text in a rejection note");
need("accent", FLOORS, GRAPHIC, "active-tab marker and other brand-red strokes");

// Filled controls: the label on the fill, and the fill against the surface behind it.
need("on-brand", ["brand-solid", "brand-solid-hover"], TEXT, "primary button and success toast text");
need("on-danger", ["danger-solid", "danger-solid-hover"], TEXT, "danger button and error toast text");
need("brand-solid", FLOORS, GRAPHIC, "primary button edge");
need("brand-solid-hover", FLOORS, GRAPHIC, "primary button edge on hover");
need("danger-solid", FLOORS, GRAPHIC, "danger button edge");
need("danger-solid-hover", FLOORS, GRAPHIC, "danger button edge on hover");

// Outlines and focus.
need("line-strong", ["canvas", "surface", "surface-raised", "surface-sunken"], GRAPHIC, "control outline");
// The sign-in card sits on the sidebar-coloured page backdrop; in the dark theme its edge is the only
// thing telling the two apart (surface on sidebar is about 1.04:1).
need("line-strong", ["sidebar"], GRAPHIC, "sign-in card edge against the page backdrop");
// The ring is also the keyboard focus indicator on menu items: over surface-raised, and over
// surface-hover while the item is highlighted. (A hover tint on its own is ~1.2:1 and never counts.)
need("focus", SURFACES, GRAPHIC, "focus ring, including on menu items");

// Status chips: the text on its own tint.
for (const tone of TONES) need(`tone-${tone}-ink`, [`tone-${tone}`], TEXT, `${tone} badge text`);
need("tone-coral-ink", ["surface", "surface-raised"], TEXT, "overdue notice text on a card");

// The parts of the stock bar against the card they are drawn on.
for (const part of ["available", "reserved", "out", "damaged"]) {
  need(`meter-${part}`, ["surface", "surface-raised"], GRAPHIC, "stock bar segment");
}

// The sidebar and mobile top bar.
need("sidebar-ink", SIDEBAR, TEXT, "sidebar text");
need("sidebar-ink", SIDEBAR, GRAPHIC, "sidebar focus ring (drawn in the text colour)");
need("sidebar-ink-muted", SIDEBAR, TEXT, "sidebar section labels and secondary text");
need("sidebar-marker", SIDEBAR, GRAPHIC, "active page marker");
need("sidebar", ["sidebar-marker"], TEXT, "the count on the notifications bell");
need("sidebar-marker", SIDEBAR, GRAPHIC, "the notifications count badge against the header");

describe.each(Object.entries(THEMES))("%s theme colour contrast", (_name, tokens: Tokens) => {
  it("defines every token the pairs refer to", () => {
    const missing = [...new Set(pairs.flatMap((p) => [p.fg, p.bg]))].filter((token) => !tokens[token]);
    expect(missing).toEqual([]);
  });

  it("meets WCAG AA for every pair drawn together", () => {
    const failures = pairs
      .map((p) => ({ ...p, ratio: contrastRatio(tokens[p.fg], tokens[p.bg]) }))
      .filter((p) => p.ratio < p.min)
      .map((p) => `${p.fg} on ${p.bg} is ${p.ratio.toFixed(2)}:1, needs ${p.min}:1 (${p.what})`);
    expect(failures).toEqual([]);
  });
});

describe("status tones stay distinguishable from one another", () => {
  // A chip is told apart by its tint and by its text colour; either difference will do. The light
  // theme keeps the original, deliberately quiet tints; the dark theme is held to a higher bar.
  const MINIMUM = { light: 10, dark: 15 } as const;

  it.each(Object.entries(THEMES))("%s theme", (name, tokens: Tokens) => {
    const tooClose: string[] = [];
    for (const [i, a] of TONES.entries()) {
      for (const b of TONES.slice(i + 1)) {
        const tint = colourDifference(tokens[`tone-${a}`], tokens[`tone-${b}`]);
        const text = colourDifference(tokens[`tone-${a}-ink`], tokens[`tone-${b}-ink`]);
        const apart = Math.max(tint, text);
        if (apart < MINIMUM[name as keyof typeof MINIMUM])
          tooClose.push(`${a} and ${b}: ${apart.toFixed(1)}`);
      }
    }
    expect(tooClose).toEqual([]);
  });
});

describe("the dark theme keeps the brand recognisable", () => {
  it("uses tints of the brand blue and red, not black or pure white", () => {
    const { canvas, surface, ink } = THEMES.dark;
    // Blue-tinted neutrals: blue is the strongest channel on every dark surface.
    for (const hex of [canvas, surface, THEMES.dark["surface-raised"], THEMES.dark["surface-sunken"]]) {
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
      expect(b).toBeGreaterThan(r);
      expect(b).toBeGreaterThan(g);
      expect(hex).not.toBe("#000000");
    }
    expect(ink).not.toBe("#ffffff");
  });

  it("leaves the light theme on the original brand colours", () => {
    expect(THEMES.light.brand).toBe("#171b60");
    expect(THEMES.light.accent).toBe("#86090f");
  });
});
