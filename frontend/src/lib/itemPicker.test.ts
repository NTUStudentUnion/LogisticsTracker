import { describe, expect, it } from "vitest";
import { itemOptions, locationGroups, storedItemKey, storedItemOptions } from "./itemPicker";
import { buildView, groupsFor, rankOptions } from "./picker";

const table = {
  id: 1,
  name: "Folding table",
  owner_name: "OSC",
  location: 10,
  location_name: "SU Store Room",
  available: 4,
  cover: "/api/v1/items/1/images/5/file/",
};
const tent = {
  id: 2,
  name: "Tent",
  owner_name: "WIC",
  location: 11,
  location_name: "Athena",
  available: 0,
  cover: null,
};
const chair = {
  id: 3,
  name: "Chair",
  owner_name: "OSC",
  location: 10,
  location_name: "SU Store Room",
  available: 12,
};

describe("item options", () => {
  it("lead with the name, say who owns it and how many can still be promised, and are sorted", () => {
    const options = itemOptions([table, tent, chair]);
    expect(options.map((o) => o.label)).toEqual(["Chair", "Folding table", "Tent"]);
    expect(options[1]).toMatchObject({
      value: "1",
      detail: "Owned by OSC",
      tag: "4 available",
      tagTone: "neutral",
      group: "10",
      image: "/api/v1/items/1/images/5/file/",
    });
    expect(options[2]).toMatchObject({ tag: "0 available", tagTone: "red", image: null });
    expect(options[0]!.image).toBeNull(); // an item with no `cover` at all
  });

  it("add back what a loan being edited already holds", () => {
    const [option] = itemOptions([tent], { availableByItem: { 2: 3 } });
    expect(option).toMatchObject({ tag: "3 available", tagTone: "neutral" });
  });

  it("cannot be chosen twice on one loan, but a line keeps its own", () => {
    const options = itemOptions([table, chair], { taken: new Set(["1", "3"]), current: "1" });
    const byValue = Object.fromEntries(options.map((o) => [o.value, o]));
    expect(byValue["1"]!.disabled).toBe(false);
    expect(byValue["3"]).toMatchObject({ disabled: true, disabledNote: "Already on this loan" });
  });

  it("are found by name, by owner and by room", () => {
    const options = itemOptions([table, tent, chair]);
    const found = (query: string) => rankOptions(options, query).map((o) => o.label);
    expect(found("tabl")).toEqual(["Folding table"]);
    expect(found("wic")).toEqual(["Tent"]);
    expect(found("athena")).toEqual(["Tent"]);
    expect(found("store room")).toEqual(["Chair", "Folding table"]);
  });

  it("are grouped by the room they are kept in", () => {
    const options = itemOptions([table, tent, chair]);
    const groups = groupsFor(options, locationGroups([table, tent, chair]));
    expect(groups.map((g) => g.label)).toEqual(["Athena", "SU Store Room"]);
    const view = buildView(options, groups, "", null);
    expect(view.sections.map((s) => s.options.map((o) => o.label))).toEqual([
      ["Tent"],
      ["Chair", "Folding table"],
    ]);
  });
});

describe("locations", () => {
  it("are listed once each, alphabetically", () => {
    expect(locationGroups([tent, table, chair]).map((g) => g.label)).toEqual(["Athena", "SU Store Room"]);
  });
});

describe("what is in storage", () => {
  const stored = [
    { name: "Banner", location: 10, location_name: "SU Store Room", stored_qty: 2 },
    { name: "Archive boxes", location: 11, location_name: "Athena", stored_qty: 14 },
  ];

  it("is offered under its room, found the way the form finds it", () => {
    const options = storedItemOptions(stored);
    expect(options.map((o) => o.label)).toEqual(["Archive boxes", "Banner"]);
    expect(options[1]).toMatchObject({ value: "10|Banner", tag: "2 stored", group: "10" });
    expect(options[1]!.value).toBe(storedItemKey(stored[0]!));
  });

  it("is found by the room it is in", () => {
    expect(rankOptions(storedItemOptions(stored), "athena").map((o) => o.label)).toEqual(["Archive boxes"]);
  });
});
