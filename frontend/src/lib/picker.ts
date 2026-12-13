/**
 * The pure half of the searchable pickers (`components/Combobox.tsx`): what is shown for a search and a
 * category, in what order, and where the arrow keys go. No React and no DOM, so it is tested in Node.
 *
 * A picker has *options* (a committee, an item) and optional *groups* (the category an option sits in: a
 * committee's division, an item's location). People narrow a long list two ways, by typing and by choosing
 * a category, and both are done here.
 */

export type PickerTone = "neutral" | "blue" | "yellow" | "sky" | "teal" | "red" | "coral";

export interface PickerOption {
  /** What the form stores: an id as text. The empty string is reserved for "no choice" (see `allLabel`). */
  value: string;
  /** The name in full. It leads every row and is what a person reads in the closed picker. */
  label: string;
  /** An abbreviation (OSC). Searched ahead of the words of the label, and shown as a tag unless `tag` is set. */
  short?: string;
  /** What is shown in the tag beside the label, when it is not `short` ("4 available"). */
  tag?: string;
  tagTone?: PickerTone;
  /** A second line under the label. */
  detail?: string;
  /** The category the option sits in (a group's `value`). Options with none sit in the group "". */
  group?: string;
  /** Words matched when searching and never shown (an item's owner, a committee's division). */
  keywords?: string;
  /** A photo to show, when the picker is asked to (`undefined`: this option has none to show). */
  image?: string | null;
  disabled?: boolean;
  /** Why it cannot be chosen, shown in place of the detail. */
  disabledNote?: string;
  /**
   * Listed ahead of the rest: the committees the signed-in person belongs to. Browsing puts them in a section
   * of their own at the top and a search puts them first among equally good matches (see `buildView`).
   */
  pinned?: boolean;
}

export interface PickerGroup {
  value: string;
  label: string;
  tone?: PickerTone;
}

/** The groups that have at least one option, in the order given; a group nobody declared goes last. */
export function groupsFor(options: PickerOption[], known: readonly PickerGroup[]): PickerGroup[] {
  const used = new Set(options.map(groupOf));
  const declared = known.filter((group) => used.has(group.value));
  const seen = new Set(declared.map((group) => group.value));
  const strays = [...used]
    .filter((value) => !seen.has(value))
    .map((value) => ({ value, label: value || "Other" }));
  return [...declared, ...strays];
}

export const groupOf = (option: PickerOption) => option.group ?? "";

// --- Searching ---------------------------------------------------------------------------------------
/**
 * Text as it is compared: lower case, accents and apostrophes gone, every other run of punctuation or
 * space one space. "Students' Union" and "students union" are then the same, and so are "U-Shop" and
 * "u shop". Letters and digits of any script are kept, so a name in Chinese can still be searched.
 */
export function fold(text: string): string {
  return text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/['’`]/g, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

const words = (text: string) => (text ? text.split(" ") : []);

/** What one word of a search is worth against one option: 0 when it matches nothing. */
function tokenScore(token: string, option: PickerOption): number {
  const short = fold(option.short ?? "");
  const label = fold(option.label);
  let best = 0;
  if (short) {
    if (short === token) best = 100;
    else if (short.startsWith(token)) best = 80;
    else if (short.includes(token)) best = 40;
    else if (short.replaceAll(" ", "").includes(token)) best = 35; // "ushop" finds U-SHOP
  }
  if (label === token) best = Math.max(best, 90);
  else if (label.startsWith(token)) best = Math.max(best, 75);
  else if (words(label).some((word) => word.startsWith(token))) best = Math.max(best, 70);
  else if (label.includes(token)) best = Math.max(best, 30);
  else if (label.replaceAll(" ", "").includes(token)) best = Math.max(best, 25);
  if (best < 10) {
    const rest = fold(`${option.keywords ?? ""} ${option.detail ?? ""}`);
    if (rest.includes(token)) best = 10;
  }
  return best;
}

/** How well an option answers a search, or -1 when some word of it matches nothing. Empty search: 0. */
export function matchScore(option: PickerOption, query: string): number {
  const tokens = words(fold(query));
  let total = 0;
  for (const token of tokens) {
    const score = tokenScore(token, option);
    if (score === 0) return -1;
    total += score;
  }
  return total;
}

/**
 * The options that answer a search, best first. A better match always beats a pinned one; among equally good
 * matches the pinned come first, then the order they came in. With no search it is the options as given (the
 * pinned moved to the front, otherwise in the same order), so a list that is already in a sensible order
 * stays in it.
 */
export function rankOptions(options: PickerOption[], query: string): PickerOption[] {
  const pinFirst = (a: PickerOption, b: PickerOption) =>
    Number(Boolean(b.pinned)) - Number(Boolean(a.pinned));
  if (!fold(query)) {
    return options.some((option) => option.pinned) ? [...options].sort(pinFirst) : options; // a stable sort
  }
  return options
    .map((option, index) => ({ option, index, score: matchScore(option, query) }))
    .filter((row) => row.score >= 0)
    .sort((a, b) => b.score - a.score || pinFirst(a.option, b.option) || a.index - b.index)
    .map((row) => row.option);
}

/** How many options each group has that answer the search (the numbers on the category chips). */
export function countByGroup(options: PickerOption[], query: string): Map<string, number> {
  const counts = new Map<string, number>();
  for (const option of rankOptions(options, query)) {
    counts.set(groupOf(option), (counts.get(groupOf(option)) ?? 0) + 1);
  }
  return counts;
}

// --- What is on screen -------------------------------------------------------------------------------
export interface PickerSection {
  /** Set when the section has a heading under a category: only in the browsing view, with every category showing. */
  group?: PickerGroup;
  /** The section of pinned options ("Your committees") at the top of the browsing view; it has no `group`. */
  pinned?: boolean;
  options: PickerOption[];
}

export interface PickerView {
  sections: PickerSection[];
  /** Every option on screen in reading order: what the arrow keys walk through. */
  shown: PickerOption[];
  /** True when the list is under headings (no search, no category chosen, and more than one heading to show). */
  grouped: boolean;
  /** True when some options are pinned and some are not, so a row should say which it is. */
  marksPinned: boolean;
}

/**
 * Browsing (nothing typed, no category chosen) shows every option under its category's heading. Typing
 * or choosing a category shows one flat list instead, best match first, because headings would break up
 * a ranking and a single category needs none.
 *
 * Pinned options (a person's own committees) come first. Browsing lists them in a section of their own, above
 * the categories and not repeated beneath them; a flat list puts them first among equal matches. When every
 * option is pinned, or none is, pinning means nothing and the list is as it would be without it (a member
 * who belongs to one committee is not shown a heading for it).
 */
export function buildView(
  options: PickerOption[],
  groups: readonly PickerGroup[],
  query: string,
  group: string | null,
): PickerView {
  const split = options.some((option) => option.pinned) && options.some((option) => !option.pinned);
  const narrowed = group === null ? options : options.filter((option) => groupOf(option) === group);
  const ranked = rankOptions(narrowed, query);
  const grouped = group === null && !fold(query) && (groups.length > 1 || split);
  const sections: PickerSection[] = grouped
    ? [
        ...(split ? [{ pinned: true, options: ranked.filter((option) => option.pinned) }] : []),
        ...groups.map((g) => ({
          group: g,
          options: ranked.filter((option) => groupOf(option) === g.value && !(split && option.pinned)),
        })),
      ].filter((section) => section.options.length > 0)
    : [{ options: ranked }];
  return { sections, shown: sections.flatMap((section) => section.options), grouped, marksPinned: split };
}

// --- The keyboard ------------------------------------------------------------------------------------
export type Move = "next" | "prev" | "first" | "last";

/** The value the arrow keys land on next, skipping what cannot be chosen and wrapping round the ends. */
export function moveActive(shown: PickerOption[], current: string | null, move: Move): string | null {
  const enabled = shown.filter((option) => !option.disabled);
  if (enabled.length === 0) return null;
  const at = enabled.findIndex((option) => option.value === current);
  if (move === "first") return enabled[0]!.value;
  if (move === "last") return enabled[enabled.length - 1]!.value;
  if (move === "next") return enabled[(at + 1) % enabled.length]!.value;
  return enabled[at <= 0 ? enabled.length - 1 : at - 1]!.value;
}

/** The highlighted option, kept if it is still on screen and can be chosen, otherwise the first that can. */
export function settleActive(shown: PickerOption[], current: string | null): string | null {
  const kept = shown.find((option) => option.value === current && !option.disabled);
  return kept ? kept.value : (shown.find((option) => !option.disabled)?.value ?? null);
}

/** Roving through the category chips with the arrow keys: the chip to go to, `null` standing for "All". */
export function moveChip(
  order: readonly (string | null)[],
  current: string | null,
  step: 1 | -1 | "first" | "last",
): string | null {
  if (step === "first") return order[0] ?? null;
  if (step === "last") return order[order.length - 1] ?? null;
  const at = order.indexOf(current);
  return order[(at + step + order.length) % order.length] ?? null;
}

/**
 * Where to scroll a list so a row is fully in view: the new `scrollTop`, or `null` when it already is.
 * `cover` is the height of a sticky heading that hides the top of the list. Done by hand (not
 * `scrollIntoView`) because that scrolls every ancestor, the page included, and a popover that has not
 * been positioned yet can be far off screen.
 */
export function scrollToReveal(
  row: { top: number; height: number },
  view: { scrollTop: number; height: number },
  cover = 0,
): number | null {
  if (row.top - cover < view.scrollTop) return Math.max(0, row.top - cover);
  const bottom = row.top + row.height;
  if (bottom > view.scrollTop + view.height) return bottom - view.height;
  return null;
}

/** What a screen reader is told when the list changes ("3 committees", "No committees match “x”"). */
export function resultsAnnouncement(count: number, noun: string, query: string): string {
  const typed = query.trim();
  if (count === 0) return typed ? `No ${noun}s match “${typed}”.` : `No ${noun}s to choose from.`;
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}
