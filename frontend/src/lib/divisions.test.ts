import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  DIVISIONS,
  DIVISION_GROUPS,
  committeeGroups,
  committeeLabel,
  committeeOption,
  committeeOptions,
  divisionLabel,
} from "./divisions";
import { rankOptions } from "./picker";

const osc = { id: 1, name: "OSC", full_name: "Operations Support Committee", division: "secretariat" };
const wic = { id: 2, name: "WIC", full_name: "Wellbeing Initiatives Committee", division: "policy" };
const union = { id: 3, name: "STUDENTS UNION", full_name: "NTU Students' Union", division: "" };
const bare = { id: 4, name: "NEWCO" }; // made before the full name existed, or without one

describe("a committee's name", () => {
  it("is the full name, or the short name when there is none", () => {
    expect(committeeLabel(osc)).toBe("Operations Support Committee");
    expect(committeeLabel(bare)).toBe("NEWCO");
    expect(committeeLabel({ name: "X", full_name: "   " })).toBe("X");
  });
});

describe("committee options", () => {
  it("lead with the full name and tag it with the abbreviation, in its division's colour", () => {
    expect(committeeOption(osc)).toMatchObject({
      value: "1",
      label: "Operations Support Committee",
      short: "OSC",
      group: "secretariat",
      tagTone: "yellow",
    });
  });

  it("have no tag when the short name is all there is", () => {
    const option = committeeOption(bare);
    expect(option.label).toBe("NEWCO");
    expect(option.short).toBeUndefined();
    expect(option.group).toBe("");
  });

  it("are found by abbreviation, by full name and by division", () => {
    const options = committeeOptions([osc, wic, union, bare]);
    const found = (query: string) => rankOptions(options, query).map((o) => o.value);
    expect(found("osc")).toEqual(["1"]);
    expect(found("operations support")).toEqual(["1"]);
    expect(found("policy")).toEqual(["2"]);
    expect(found("students union")).toEqual(["3"]);
    expect(found("newco")).toEqual(["4"]);
  });

  it("come sorted by full name", () => {
    expect(committeeOptions([wic, osc, union, bare]).map((o) => o.label)).toEqual([
      "NEWCO",
      "NTU Students' Union",
      "Operations Support Committee",
      "Wellbeing Initiatives Committee",
    ]);
  });

  it("are grouped under the divisions that have a committee, in the union's order", () => {
    const groups = committeeGroups(committeeOptions([osc, wic, union]));
    expect(groups.map((g) => g.label)).toEqual(["Policy", "Secretariat", "Whole union"]);
  });
});

describe("divisions", () => {
  it("are the union's five, in its order, and the union itself last", () => {
    expect(DIVISIONS.map((d) => d.label)).toEqual([
      "Policy",
      "Finance",
      "Student Activities",
      "Communications",
      "Secretariat",
    ]);
    expect(DIVISION_GROUPS.at(-1)).toMatchObject({ value: "", label: "Whole union" });
    expect(divisionLabel("student_activities")).toBe("Student Activities");
    expect(divisionLabel("")).toBe("Whole union");
    expect(divisionLabel(undefined)).toBe("Whole union");
    expect(divisionLabel("nonsense")).toBe("");
  });

  it("each have a colour of their own", () => {
    const tones = DIVISION_GROUPS.map((d) => d.tone);
    expect(new Set(tones).size).toBe(tones.length);
  });
});

// The values and labels are written twice, here and in the backend. The backend is plain text in the
// repository, so it is read and compared (skipped where `backend/` is not mounted, as in the frontend
// container).
describe("the backend's divisions", () => {
  let source: string | null = null;
  try {
    source = readFileSync(
      fileURLToPath(new URL("../../../backend/apps/catalog/models.py", import.meta.url)),
      "utf8",
    );
  } catch {
    source = null;
  }

  it.skipIf(source === null)("are the ones the frontend lists, in the same order", () => {
    const block = source!.match(/class Division\(models\.TextChoices\):([\s\S]*?)\nclass /)?.[1] ?? "";
    const backend = [...block.matchAll(/^\s+[A-Z_]+ = "([a-z_]+)", "([^"]+)"/gm)].map(([, value, label]) => ({
      value,
      label,
    }));
    expect(backend.length).toBeGreaterThan(0);
    expect(DIVISIONS.map(({ value, label }) => ({ value, label }))).toEqual(backend);
  });
});
