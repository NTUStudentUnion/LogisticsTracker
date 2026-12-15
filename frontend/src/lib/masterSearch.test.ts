import { describe, expect, it } from "vitest";
import {
  MIN_QUERY_LENGTH,
  buildSections,
  flattenSections,
  isSearchShortcut,
  isSearchable,
  matchPages,
  moveHighlight,
  normaliseQuery,
  searchAnnouncement,
  searchableSources,
  seeAllPath,
  visiblePages,
  type KeyPress,
  type SearchPage,
  type SearchResult,
} from "./masterSearch";
import { SEARCH_PAGES } from "@/layout/navigation";

const PAGES: SearchPage[] = [
  { to: "/", label: "Dashboard", keywords: "home", section: "Pages" },
  {
    to: "/inventory",
    label: "Inventory",
    anyOf: ["inventory.view"],
    keywords: "equipment",
    section: "Pages",
  },
  { to: "/loans", label: "Loans", anyOf: ["loans.view"], section: "Pages" },
  {
    to: "/admin/users",
    label: "Users",
    anyOf: ["users.manage"],
    keywords: "people",
    section: "Administration",
  },
  { to: "/settings/profile", label: "My profile", keywords: "theme", section: "Settings" },
];

const holding =
  (...held: string[]) =>
  (...codes: string[]) =>
    codes.some((code) => held.includes(code));

describe("what can be searched", () => {
  it("needs two letters, ignoring spaces and punctuation", () => {
    expect(MIN_QUERY_LENGTH).toBe(2);
    expect(isSearchable("")).toBe(false);
    expect(isSearchable(" a ")).toBe(false);
    expect(isSearchable("--")).toBe(false);
    expect(isSearchable("ta")).toBe(true);
    expect(isSearchable("a b")).toBe(true);
  });

  it("trims a search and makes runs of spaces one", () => {
    expect(normaliseQuery("  folding   table ")).toBe("folding table");
  });

  it("searches only the lists the person's role can see", () => {
    expect(searchableSources(holding())).toEqual([]);
    expect(searchableSources(holding("loans.view"))).toEqual(["loans"]);
    expect(searchableSources(holding("inventory.manage", "storage.view_all", "users.manage"))).toEqual([
      "items",
      "storage",
      "people",
    ]);
  });

  it("offers only the pages the person can open", () => {
    expect(visiblePages(PAGES, holding("loans.view")).map((page) => page.to)).toEqual([
      "/",
      "/loans",
      "/settings/profile",
    ]);
  });

  it("knows a page for every route in the sidebar, and gates the admin ones", () => {
    const paths = SEARCH_PAGES.map((page) => page.to);
    for (const path of ["/", "/inventory", "/loans", "/storage", "/admin/users", "/settings/profile"]) {
      expect(paths).toContain(path);
    }
    expect(new Set(paths).size).toBe(paths.length);
    for (const page of SEARCH_PAGES.filter((page) => page.to.startsWith("/admin"))) {
      expect(page.anyOf?.length).toBeGreaterThan(0);
    }
  });
});

describe("matching pages", () => {
  it("finds a page by its name, best first", () => {
    expect(matchPages(PAGES, "inv").map((page) => page.to)).toEqual(["/inventory"]);
    expect(matchPages(PAGES, "users")[0].to).toBe("/admin/users");
  });

  it("finds a page by the words people use for it", () => {
    expect(matchPages(PAGES, "equipment").map((page) => page.to)).toEqual(["/inventory"]);
    expect(matchPages(PAGES, "people").map((page) => page.to)).toEqual(["/admin/users"]);
    expect(matchPages(PAGES, "dark").map((page) => page.to)).toEqual([]);
    expect(matchPages(PAGES, "theme").map((page) => page.to)).toEqual(["/settings/profile"]);
  });

  it("finds nothing for an empty search and keeps to the limit", () => {
    expect(matchPages(PAGES, "  ")).toEqual([]);
    expect(matchPages(PAGES, "s", 2)).toHaveLength(2);
  });
});

describe("the results", () => {
  const row = (group: SearchResult["group"], id: string): SearchResult => ({
    id: `${group}-${id}`,
    group,
    to: `/${group}/${id}`,
    label: id,
  });

  it("puts pages first, then each list with matches, and leaves empty lists out", () => {
    const sections = buildSections(
      [PAGES[1]],
      {
        loans: { results: [row("loans", "1")], count: 1 },
        items: { results: [row("items", "1"), row("items", "2")], count: 9 },
        storage: { results: [], count: 0 },
      },
      "table",
    );
    expect(sections.map((section) => section.key)).toEqual(["pages", "items", "loans"]);
    expect(sections[0].results[0]).toMatchObject({
      id: "pages-/inventory",
      to: "/inventory",
      detail: undefined,
    });
    expect(sections[1]).toMatchObject({
      more: 7,
      seeAll: { id: "items-see-all", to: "/inventory?q=table", label: "See all 9 in Equipment" },
    });
    expect(sections[2]).toMatchObject({ more: 0, seeAll: undefined });
  });

  it("says which part of the app a settings or admin page is in", () => {
    const [pages] = buildSections([PAGES[3]], {}, "users");
    expect(pages.results[0].detail).toBe("Administration");
  });

  it("sends See all to the list page with the search typed in", () => {
    expect(seeAllPath("items", " folding  table ")).toBe("/inventory?q=folding%20table");
    expect(seeAllPath("loans", "osc")).toBe("/loans?view=all&q=osc");
    expect(seeAllPath("storage", "a&b")).toBe("/storage?view=all&q=a%26b");
    expect(seeAllPath("people", "priya")).toBe("/admin/users?q=priya");
  });

  it("walks the rows in order with the arrow keys, See all last in its section", () => {
    const rows = flattenSections(
      buildSections(
        [],
        {
          items: { results: [row("items", "1")], count: 3 },
          loans: { results: [row("loans", "1")], count: 1 },
        },
        "x",
      ),
    );
    expect(rows.map((r) => r.id)).toEqual(["items-1", "items-see-all", "loans-1"]);
  });

  it("wraps at the ends", () => {
    const rows = flattenSections(
      buildSections(
        [PAGES[0]],
        { loans: { results: [row("loans", "1"), row("loans", "2")], count: 2 } },
        "x",
      ),
    );
    const ids = rows.map((r) => r.id);
    expect(ids).toEqual(["pages-/", "loans-1", "loans-2"]);
    expect(moveHighlight(rows, null, "next")).toBe("pages-/");
    expect(moveHighlight(rows, null, "prev")).toBe("loans-2");
    expect(moveHighlight(rows, "loans-2", "next")).toBe("pages-/");
    expect(moveHighlight(rows, "pages-/", "prev")).toBe("loans-2");
    expect(moveHighlight(rows, "loans-1", "first")).toBe("pages-/");
    expect(moveHighlight(rows, "loans-1", "last")).toBe("loans-2");
    expect(moveHighlight([], "loans-1", "next")).toBeNull();
  });

  it("tells a screen reader how the search went", () => {
    expect(searchAnnouncement(0, "", false)).toBe("");
    expect(searchAnnouncement(0, "a", false)).toBe("Type at least 2 letters to search.");
    expect(searchAnnouncement(0, "tab", true)).toBe("Searching.");
    expect(searchAnnouncement(0, "tab", false)).toBe("Nothing matches “tab”.");
    expect(searchAnnouncement(1, "tab", false)).toMatch(/^1 result for “tab”\./);
    expect(searchAnnouncement(4, "tab", false)).toMatch(/^4 results for “tab”\./);
  });
});

describe("the keyboard shortcut", () => {
  const press = (key: string, extra: Partial<KeyPress> = {}): KeyPress => ({
    key,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    target: { tagName: "BODY" },
    ...extra,
  });

  it("opens on a slash outside a field, as in Google Cloud's console", () => {
    expect(isSearchShortcut(press("/"))).toBe(true);
    expect(isSearchShortcut(press("/", { target: { tagName: "input" } }))).toBe(false);
    expect(isSearchShortcut(press("/", { target: { tagName: "TEXTAREA" } }))).toBe(false);
    expect(isSearchShortcut(press("/", { target: { tagName: "DIV", isContentEditable: true } }))).toBe(false);
    expect(isSearchShortcut(press("/", { ctrlKey: true }))).toBe(false);
  });

  it("opens on Ctrl+K or Command+K anywhere, but not with Alt", () => {
    expect(isSearchShortcut(press("k", { ctrlKey: true }))).toBe(true);
    expect(isSearchShortcut(press("K", { metaKey: true, target: { tagName: "INPUT" } }))).toBe(true);
    expect(isSearchShortcut(press("k", { ctrlKey: true, altKey: true }))).toBe(false);
    expect(isSearchShortcut(press("k"))).toBe(false);
  });
});
