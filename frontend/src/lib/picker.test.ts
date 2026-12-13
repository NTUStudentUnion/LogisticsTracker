import { describe, expect, it } from "vitest";
import {
  buildView,
  countByGroup,
  fold,
  groupsFor,
  matchScore,
  moveActive,
  moveChip,
  rankOptions,
  resultsAnnouncement,
  scrollToReveal,
  settleActive,
  type PickerGroup,
  type PickerOption,
} from "./picker";

const option = (value: string, label: string, rest: Partial<PickerOption> = {}): PickerOption => ({
  value,
  label,
  ...rest,
});

const OSC = option("1", "Operations Support Committee", { short: "OSC", group: "secretariat" });
const ITC = option("2", "Information and Technology Committee", { short: "ITC", group: "secretariat" });
const WIC = option("3", "Wellbeing Initiatives Committee", { short: "WIC", group: "policy" });
const RPC = option("4", "Research and Policy Committee", { short: "RPC", group: "policy" });
const USHOP = option("5", "U-Shop Committee", { short: "U-SHOP", group: "finance" });
const UNION = option("6", "NTU Students' Union", { group: "" });
const ALL = [OSC, ITC, WIC, RPC, USHOP, UNION];

const GROUPS: PickerGroup[] = [
  { value: "policy", label: "Policy" },
  { value: "finance", label: "Finance" },
  { value: "secretariat", label: "Secretariat" },
  { value: "", label: "Whole union" },
];

const values = (options: PickerOption[]) => options.map((o) => o.value);

describe("fold", () => {
  it("compares text without capitals, accents, apostrophes or punctuation", () => {
    expect(fold("Students' Union")).toBe("students union");
    expect(fold("Students’ Union")).toBe("students union");
    expect(fold("U-SHOP")).toBe("u shop");
    expect(fold("  Café   Table ")).toBe("cafe table");
    expect(fold("Meeting Room (SAC)")).toBe("meeting room sac");
  });

  it("keeps letters and digits of any script", () => {
    expect(fold("椅子 12")).toBe("椅子 12");
  });
});

describe("searching", () => {
  it("returns the options as given when nothing is typed", () => {
    expect(rankOptions(ALL, "")).toBe(ALL);
    expect(rankOptions(ALL, "   ")).toBe(ALL);
  });

  it("finds a committee by its abbreviation, and an exact one comes first", () => {
    const decoy = option("9", "Oscar's Catering", { group: "finance" });
    expect(values(rankOptions([decoy, OSC], "osc"))).toEqual(["1", "9"]);
    expect(values(rankOptions(ALL, "wic"))).toEqual(["3"]);
  });

  it("finds a committee by the words of its full name, in any order, by a part of each word", () => {
    expect(values(rankOptions(ALL, "support comm"))).toEqual(["1"]);
    expect(values(rankOptions(ALL, "committee support"))).toEqual(["1"]);
    expect(values(rankOptions(ALL, "wellb"))).toEqual(["3"]);
  });

  it("needs every word to match something", () => {
    expect(rankOptions(ALL, "support zebra")).toEqual([]);
  });

  it("does not mind capitals, apostrophes or hyphens", () => {
    expect(values(rankOptions(ALL, "STUDENTS UNION"))).toEqual(["6"]);
    expect(values(rankOptions(ALL, "students' union"))).toEqual(["6"]);
    expect(values(rankOptions(ALL, "u-shop"))).toEqual(["5"]);
    expect(values(rankOptions(ALL, "ushop"))).toEqual(["5"]);
  });

  it("ranks a word at the start of the name above one inside it, and keeps ties in order", () => {
    const list = [
      option("a", "Wellbeing Table", {}),
      option("b", "Tablet charger", {}),
      option("c", "Folding table", {}),
      option("d", "Table", {}),
    ];
    // "d" starts with it exactly, "b" starts with it, "a" and "c" only have it as a later word.
    expect(values(rankOptions(list, "table"))).toEqual(["d", "b", "a", "c"]);
  });

  it("matches words that are never shown (keywords) after the visible ones", () => {
    const stool = option("s", "Stool", { keywords: "OSC SU Store Room" });
    const oscar = option("o", "Oscar's table", {});
    expect(values(rankOptions([stool, oscar], "osc"))).toEqual(["o", "s"]);
    expect(matchScore(stool, "store")).toBeGreaterThan(0);
    expect(matchScore(stool, "zebra")).toBe(-1);
  });

  it("matches the detail line too", () => {
    const table = option("t", "Folding table", { detail: "Owned by WIC" });
    expect(values(rankOptions([table], "wic"))).toEqual(["t"]);
  });
});

describe("the categories", () => {
  it("lists only the groups that have an option, in the order given, and adds a stray one last", () => {
    const stray = option("z", "Odd one", { group: "elsewhere" });
    expect(groupsFor([OSC, USHOP, stray], GROUPS).map((g) => g.value)).toEqual([
      "finance",
      "secretariat",
      "elsewhere",
    ]);
    expect(groupsFor([UNION], GROUPS).map((g) => g.label)).toEqual(["Whole union"]);
    expect(groupsFor([option("n", "No group")], []).map((g) => g.label)).toEqual(["Other"]);
  });

  it("counts what answers the search in each group", () => {
    expect([...countByGroup(ALL, "")]).toEqual([
      ["secretariat", 2],
      ["policy", 2],
      ["finance", 1],
      ["", 1],
    ]);
    expect([...countByGroup(ALL, "committee")]).toEqual([
      ["secretariat", 2],
      ["policy", 2],
      ["finance", 1],
    ]);
  });
});

describe("what is on screen", () => {
  const groups = groupsFor(ALL, GROUPS);

  it("browses under a heading for each group", () => {
    const view = buildView(ALL, groups, "", null);
    expect(view.grouped).toBe(true);
    expect(view.sections.map((s) => s.group?.value)).toEqual(["policy", "finance", "secretariat", ""]);
    expect(values(view.shown)).toEqual(["3", "4", "5", "1", "2", "6"]);
  });

  it("shows one flat list, best match first, once something is typed", () => {
    const view = buildView(ALL, groups, "committee", null);
    expect(view.grouped).toBe(false);
    expect(view.sections).toHaveLength(1);
    expect(view.sections[0]!.group).toBeUndefined();
    expect(values(view.shown)).toEqual(["1", "2", "3", "4", "5"]);
  });

  it("shows one flat list for a chosen category, and searches inside it", () => {
    expect(values(buildView(ALL, groups, "", "policy").shown)).toEqual(["3", "4"]);
    expect(buildView(ALL, groups, "", "policy").grouped).toBe(false);
    expect(values(buildView(ALL, groups, "res", "policy").shown)).toEqual(["4"]);
    expect(buildView(ALL, groups, "res", "finance").shown).toEqual([]);
  });

  it("needs no headings when there is only one group", () => {
    const view = buildView([OSC, ITC], groupsFor([OSC, ITC], GROUPS), "", null);
    expect(view.grouped).toBe(false);
    expect(values(view.shown)).toEqual(["1", "2"]);
  });
});

describe("pinned options (a person's own committees)", () => {
  const pin = (...ids: string[]) => ALL.map((o) => (ids.includes(o.value) ? { ...o, pinned: true } : o));
  const mine = pin("1", "4"); // OSC (secretariat) and RPC (policy)
  const groups = groupsFor(mine, GROUPS);

  it("come first when nothing is typed, the rest keeping their order", () => {
    expect(values(rankOptions(mine, ""))).toEqual(["1", "4", "2", "3", "5", "6"]);
  });

  it("come first among equally good matches, and a better match still beats them", () => {
    // all five committees match "committee" as a later word, so only the pin tells them apart
    expect(values(rankOptions(mine, "committee"))).toEqual(["1", "4", "2", "3", "5"]);
    const decoy = option("9", "Oscar's Catering", { group: "finance", pinned: true });
    expect(values(rankOptions([decoy, OSC], "osc"))).toEqual(["1", "9"]); // the exact abbreviation wins
  });

  it("make no difference to what the chips count", () => {
    expect([...countByGroup(mine, "")]).toEqual([...countByGroup(ALL, "")]);
  });

  it("are a section of their own at the top of the browsing view, and are not listed twice", () => {
    const view = buildView(mine, groups, "", null);
    expect(view.grouped).toBe(true);
    expect(view.marksPinned).toBe(true);
    expect(view.sections.map((s) => (s.pinned ? "pinned" : s.group?.value))).toEqual([
      "pinned",
      "policy",
      "finance",
      "secretariat",
      "",
    ]);
    expect(view.sections[0]!.group).toBeUndefined();
    expect(values(view.sections[0]!.options)).toEqual(["1", "4"]);
    expect(values(view.shown)).toEqual(["1", "4", "3", "5", "2", "6"]);
    expect(new Set(view.shown).size).toBe(view.shown.length);
  });

  it("drop a category's heading once all its committees are the person's own", () => {
    const view = buildView(pin("5"), groupsFor(pin("5"), GROUPS), "", null);
    expect(view.sections.map((s) => (s.pinned ? "pinned" : s.group?.value))).toEqual([
      "pinned",
      "policy",
      "secretariat",
      "",
    ]);
  });

  it("lead a flat list, and a flat list says which are the person's own", () => {
    const typed = buildView(mine, groups, "committee", null);
    expect(typed.grouped).toBe(false);
    expect(typed.marksPinned).toBe(true);
    expect(values(typed.shown)).toEqual(["1", "4", "2", "3", "5"]);
    expect(values(buildView(mine, groups, "", "policy").shown)).toEqual(["4", "3"]);
  });

  it("still give a heading to a single category when the person's own are set apart", () => {
    const two = [{ ...OSC, pinned: true }, ITC];
    const view = buildView(two, groupsFor(two, GROUPS), "", null);
    expect(view.grouped).toBe(true);
    expect(view.sections.map((s) => (s.pinned ? "pinned" : s.group?.value))).toEqual([
      "pinned",
      "secretariat",
    ]);
    expect(values(view.shown)).toEqual(["1", "2"]);
  });

  it("mean nothing when every option is pinned, or none is", () => {
    const every = ALL.map((o) => ({ ...o, pinned: true }));
    const all = buildView(every, groupsFor(every, GROUPS), "", null);
    expect(all.marksPinned).toBe(false);
    expect(all.sections.every((s) => !s.pinned && s.group)).toBe(true);
    expect(values(all.shown)).toEqual(["3", "4", "5", "1", "2", "6"]);
    expect(buildView(ALL, groupsFor(ALL, GROUPS), "", null).marksPinned).toBe(false);
  });
});

describe("the keyboard", () => {
  const list = [option("a", "A"), option("b", "B", { disabled: true }), option("c", "C"), option("d", "D")];

  it("steps through what can be chosen, wrapping round, and skips what cannot", () => {
    expect(moveActive(list, "a", "next")).toBe("c");
    expect(moveActive(list, "d", "next")).toBe("a");
    expect(moveActive(list, "a", "prev")).toBe("d");
    expect(moveActive(list, "c", "prev")).toBe("a");
    expect(moveActive(list, null, "next")).toBe("a");
    expect(moveActive(list, null, "prev")).toBe("d");
    expect(moveActive(list, "c", "first")).toBe("a");
    expect(moveActive(list, "c", "last")).toBe("d");
  });

  it("goes nowhere when nothing can be chosen", () => {
    expect(moveActive([], null, "next")).toBeNull();
    expect(moveActive([option("x", "X", { disabled: true })], null, "first")).toBeNull();
  });

  it("keeps the highlighted option while it is shown and can be chosen, and otherwise takes the first", () => {
    expect(settleActive(list, "c")).toBe("c");
    expect(settleActive(list, "b")).toBe("a"); // cannot be chosen
    expect(settleActive(list, "gone")).toBe("a");
    expect(settleActive([], "a")).toBeNull();
  });

  it("treats the empty value as a real option (the 'all' row of a filter)", () => {
    const rows = [option("", "All committees"), option("1", "One")];
    expect(settleActive(rows, "")).toBe("");
    expect(moveActive(rows, "", "next")).toBe("1");
    expect(moveActive(rows, "1", "next")).toBe("");
  });

  it("moves between the category chips, with null standing for All", () => {
    const order = [null, "policy", "finance"];
    expect(moveChip(order, null, 1)).toBe("policy");
    expect(moveChip(order, "finance", 1)).toBeNull();
    expect(moveChip(order, null, -1)).toBe("finance");
    expect(moveChip(order, "finance", "first")).toBeNull();
    expect(moveChip(order, "policy", "last")).toBe("finance");
  });
});

describe("scrolling a row into view", () => {
  const view = { scrollTop: 100, height: 200 }; // shows 100 to 300

  it("leaves a row that is already visible alone", () => {
    expect(scrollToReveal({ top: 150, height: 40 }, view)).toBeNull();
    expect(scrollToReveal({ top: 260, height: 40 }, view)).toBeNull(); // ends exactly at the bottom
  });

  it("scrolls down just far enough for a row below", () => {
    expect(scrollToReveal({ top: 280, height: 40 }, view)).toBe(120);
  });

  it("scrolls up to a row above, leaving room for a sticky heading", () => {
    expect(scrollToReveal({ top: 60, height: 40 }, view)).toBe(60);
    expect(scrollToReveal({ top: 90, height: 40 }, view, 30)).toBe(60);
    expect(scrollToReveal({ top: 110, height: 40 }, view, 30)).toBe(80); // under the heading
    expect(scrollToReveal({ top: 10, height: 40 }, view, 30)).toBe(0); // never negative
  });
});

describe("announcements", () => {
  it("says how many there are, or that none match", () => {
    expect(resultsAnnouncement(1, "committee", "")).toBe("1 committee");
    expect(resultsAnnouncement(7, "committee", "")).toBe("7 committees");
    expect(resultsAnnouncement(0, "item", " zebra ")).toBe("No items match “zebra”.");
    expect(resultsAnnouncement(0, "item", "")).toBe("No items to choose from.");
  });
});
