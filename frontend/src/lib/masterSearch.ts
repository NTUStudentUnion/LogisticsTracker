/**
 * The pure half of the master search in the header (`layout/MasterSearch.tsx`): which pages a person can
 * be sent to, which record lists they may search, the order results are shown in, where "See all" goes,
 * what a screen reader is told and which keys open the search. No React and no DOM, so it is tested in Node.
 *
 * The server does the searching of records (each list's own `?search=`, scoped by the person's role and
 * committees, exactly as on the list pages); this file only decides what to ask and how to show it.
 */
import { fold, rankOptions, type PickerOption } from "./picker";

/** A page the search can open. `anyOf` mirrors the route's `RequirePermission`. */
export interface SearchPage {
  to: string;
  label: string;
  anyOf?: string[];
  keywords?: string;
  /** Shown beside the page in the results ("Administration"). */
  section: string;
}

/** The record lists the search asks the server about, in the order their results are shown. */
export type RecordSource = "items" | "loans" | "storage" | "people";
export type SearchGroupKey = "pages" | RecordSource;

/** Fewer letters than this find too much to be useful, so the server is not asked. */
export const MIN_QUERY_LENGTH = 2;
/** Results per group; the rest are one "See all" away, on the list page with the same search. */
export const RESULTS_PER_GROUP = 5;

export const GROUP_TITLES: Record<SearchGroupKey, string> = {
  pages: "Pages",
  items: "Equipment",
  loans: "Loans",
  storage: "Storage requests",
  people: "People",
};

/** Who may search each list: the same permissions that show its page (the API checks again). */
export const SOURCE_PERMISSIONS: Record<RecordSource, string[]> = {
  items: ["inventory.view", "inventory.manage"],
  loans: ["loans.view", "loans.view_all", "loans.manage"],
  storage: ["storage.view", "storage.view_all", "storage.manage"],
  people: ["users.manage"],
};

export const RECORD_SOURCES: RecordSource[] = ["items", "loans", "storage", "people"];

/** The search as it is sent: trimmed, with runs of spaces made one. */
export function normaliseQuery(query: string): string {
  return query.trim().replace(/\s+/g, " ");
}

/** Whether a search is long enough to send to the server. Punctuation alone does not count. */
export function isSearchable(query: string): boolean {
  return fold(query).replaceAll(" ", "").length >= MIN_QUERY_LENGTH;
}

/** The lists this person may search. */
export function searchableSources(canAny: (...codes: string[]) => boolean): RecordSource[] {
  return RECORD_SOURCES.filter((source) => canAny(...SOURCE_PERMISSIONS[source]));
}

/** The pages this person can open, in the order given. */
export function visiblePages(pages: SearchPage[], canAny: (...codes: string[]) => boolean): SearchPage[] {
  return pages.filter((page) => !page.anyOf || canAny(...page.anyOf));
}

/** The pages that answer a search, best first (the pickers' ranking). An empty search finds none. */
export function matchPages(pages: SearchPage[], query: string, limit = RESULTS_PER_GROUP): SearchPage[] {
  if (!fold(query)) return [];
  const options: PickerOption[] = pages.map((page) => ({
    value: page.to,
    label: page.label,
    keywords: `${page.keywords ?? ""} ${page.section}`,
  }));
  const byPath = new Map(pages.map((page) => [page.to, page]));
  return rankOptions(options, query)
    .slice(0, limit)
    .map((option) => byPath.get(option.value)!);
}

/** The list page that shows every match, with the search already typed in (each list keeps `q` in its URL). */
export function seeAllPath(source: RecordSource, query: string): string {
  const q = encodeURIComponent(normaliseQuery(query));
  switch (source) {
    case "items":
      return `/inventory?q=${q}`;
    case "loans":
      return `/loans?view=all&q=${q}`;
    case "storage":
      return `/storage?view=all&q=${q}`;
    case "people":
      return `/admin/users?q=${q}`;
  }
}

/** One row in the results: where it goes and what it says. */
export interface SearchResult {
  /** Unique across groups, used as the option's id for `aria-activedescendant`. */
  id: string;
  group: SearchGroupKey;
  to: string;
  label: string;
  detail?: string;
}

export interface SearchSection {
  key: SearchGroupKey;
  title: string;
  results: SearchResult[];
  /** Matches beyond the ones shown (the server's count less the rows shown). */
  more: number;
  /** A last row that opens the list page with every match, when there are more than are shown. */
  seeAll?: SearchResult;
}

/**
 * The sections to show, in order: pages first (they answer at once), then each list that has matches.
 * A list with no matches is left out rather than shown empty, so the panel stays short.
 */
export function buildSections(
  pages: SearchPage[],
  records: Partial<Record<RecordSource, { results: SearchResult[]; count: number }>>,
  query: string,
): SearchSection[] {
  const sections: SearchSection[] = [];
  if (pages.length > 0) {
    sections.push({
      key: "pages",
      title: GROUP_TITLES.pages,
      more: 0,
      results: pages.map((page) => ({
        id: `pages-${page.to}`,
        group: "pages",
        to: page.to,
        label: page.label,
        detail: page.section === "Pages" ? undefined : page.section,
      })),
    });
  }
  for (const source of RECORD_SOURCES) {
    const found = records[source];
    if (!found || found.results.length === 0) continue;
    const more = Math.max(0, found.count - found.results.length);
    sections.push({
      key: source,
      title: GROUP_TITLES[source],
      results: found.results,
      more,
      seeAll:
        more > 0
          ? {
              id: `${source}-see-all`,
              group: source,
              to: seeAllPath(source, query),
              label: `See all ${found.count} in ${GROUP_TITLES[source]}`,
            }
          : undefined,
    });
  }
  return sections;
}

/** Every row in the order the arrow keys walk them, each section's "See all" last in it. */
export function flattenSections(sections: SearchSection[]): SearchResult[] {
  return sections.flatMap((section) =>
    section.seeAll ? [...section.results, section.seeAll] : section.results,
  );
}

/** The next highlighted row for an arrow key, wrapping at the ends. `null` when nothing is shown. */
export function moveHighlight(
  rows: SearchResult[],
  current: string | null,
  move: "next" | "prev" | "first" | "last",
): string | null {
  if (rows.length === 0) return null;
  const index = rows.findIndex((row) => row.id === current);
  if (move === "first") return rows[0].id;
  if (move === "last") return rows[rows.length - 1].id;
  if (index === -1) return move === "next" ? rows[0].id : rows[rows.length - 1].id;
  const step = move === "next" ? 1 : -1;
  return rows[(index + step + rows.length) % rows.length].id;
}

/** What a screen reader is told after a search settles (a polite live region). */
export function searchAnnouncement(count: number, query: string, loading: boolean): string {
  const typed = normaliseQuery(query);
  if (!typed) return "";
  if (!isSearchable(typed)) return `Type at least ${MIN_QUERY_LENGTH} letters to search.`;
  if (loading) return "Searching.";
  if (count === 0) return `Nothing matches “${typed}”.`;
  return `${count} result${count === 1 ? "" : "s"} for “${typed}”. Use the arrow keys to move, and Enter to open.`;
}

/** The bits of a key press the shortcut needs, so it can be tested without a DOM. */
export interface KeyPress {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  /** The element the key was pressed in. */
  target: { tagName?: string; isContentEditable?: boolean } | null;
}

/** True where a key types text, so "/" there must stay a slash. */
export function isTypingTarget(target: KeyPress["target"]): boolean {
  if (!target) return false;
  if (target.isContentEditable) return true;
  const tag = (target.tagName ?? "").toUpperCase();
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

/**
 * Whether a key press opens the search: "/" (as in Google Cloud's console, outside a field) or Ctrl+K /
 * Command+K (anywhere, the usual command palette keys).
 */
export function isSearchShortcut(press: KeyPress): boolean {
  if (press.key.toLowerCase() === "k" && (press.ctrlKey || press.metaKey) && !press.altKey) return true;
  return (
    press.key === "/" && !press.ctrlKey && !press.metaKey && !press.altKey && !isTypingTarget(press.target)
  );
}
