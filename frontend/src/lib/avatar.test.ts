import { describe, expect, it } from "vitest";
import { avatarLabel, cleanName, committeeAcronym, committeeCode, committeePart } from "./avatar";

// As in the seed data: the union's own full names, and the spreadsheet's short names.
const COMMITTEES = [
  { name: "ITC", full_name: "Information and Technology Committee" },
  { name: "NTUFEST", full_name: "NTU Fest Committee" },
  { name: "U-SHOP", full_name: "U-Shop Committee" },
  { name: "USO", full_name: "Union Strategy Office" },
  { name: "STUDENTS UNION", full_name: "NTU Students' Union" },
  { name: "NEWCO" }, // no full name
];

const ITC_CHAIR = "#Students' Union-Information Technology Committee Chairperson#";

describe("a committee account", () => {
  it("shows its committee's code", () => {
    expect(avatarLabel(ITC_CHAIR)).toEqual({
      kind: "committee",
      label: "ITC",
      committee: "Information Technology Committee",
    });
  });

  it("takes the code from the committee list, whatever the words between", () => {
    expect(avatarLabel(ITC_CHAIR, { committees: COMMITTEES }).label).toBe("ITC");
    expect(
      avatarLabel("#Students' Union-NTU Fest Committee Secretary#", { committees: COMMITTEES }).label,
    ).toBe("NTUFEST");
    expect(
      avatarLabel("#Students' Union-U-Shop Committee Chairperson#", { committees: COMMITTEES }).label,
    ).toBe("U-SHOP");
    expect(
      avatarLabel("#Students' Union-Union Strategy Office Director#", { committees: COMMITTEES }).label,
    ).toBe("USO");
  });

  it("makes an acronym when the committee is not in the list", () => {
    expect(avatarLabel("#Students' Union-Wellbeing Initiatives Committee Chairperson#").label).toBe("WIC");
    expect(avatarLabel("#Students' Union-Research and Policy Committee Vice-Chairperson#").label).toBe("RPC");
    expect(avatarLabel("#Students' Union-U-Shop Committee Chairperson#").label).toBe("USC");
  });

  it("does not care about case, spacing, the prefix or the closing #", () => {
    expect(avatarLabel("#students’ union - information technology committee chairperson").label).toBe("ITC");
    expect(avatarLabel("#NTU Students' Union-Operations Support Committee#").label).toBe("OSC");
    expect(avatarLabel("Information Technology Committee").label).toBe("ITC");
  });
});

describe("any other account", () => {
  it("shows the first letter of the name, without the #", () => {
    expect(avatarLabel("#TAN AH KOW#")).toEqual({ kind: "person", label: "T" });
    expect(avatarLabel("#lim wei ling#").label).toBe("L");
    expect(avatarLabel("Admin").label).toBe("A");
    expect(avatarLabel("## (Jane) Doe ##").label).toBe("J");
  });

  it("is not a committee for a role that is not a committee", () => {
    expect(avatarLabel("#Students' Union-President#")).toEqual({ kind: "person", label: "S" });
    expect(avatarLabel("#Students' Union-Committee Chairperson#").kind).toBe("person");
    expect(avatarLabel("#Office Manager#")).toEqual({ kind: "person", label: "O" });
    expect(avatarLabel("#Committeeman Lee#").kind).toBe("person");
  });

  it("keeps letters that are not Latin", () => {
    expect(avatarLabel("#陳大文#").label).toBe("陳");
    expect(avatarLabel("#élise#").label).toBe("É");
  });

  it("falls back to the email, then to ?", () => {
    expect(avatarLabel("", { email: "#ABC123#@e.ntu.edu.sg" }).label).toBe("A");
    expect(avatarLabel("###", { email: "#jdoe@ntu.edu.sg" }).label).toBe("J");
    expect(avatarLabel(null).label).toBe("?");
    expect(avatarLabel(undefined, { email: null }).label).toBe("?");
    expect(avatarLabel("   ").label).toBe("?");
    expect(avatarLabel("#").label).toBe("?");
  });
});

describe("the pieces", () => {
  it("cleans the # and punctuation from both ends only", () => {
    expect(cleanName("#Students' Union-ITC#")).toBe("Students' Union-ITC");
    expect(cleanName("  ## Jane ##  ")).toBe("Jane");
    expect(cleanName(null)).toBe("");
  });

  it("finds the committee part, or nothing", () => {
    expect(committeePart(ITC_CHAIR)).toBe("Information Technology Committee");
    expect(committeePart("#TAN AH KOW#")).toBeNull();
    expect(committeePart("")).toBeNull();
  });

  it("makes acronyms from the words that count", () => {
    expect(committeeAcronym("Information and Technology Committee")).toBe("ITC");
    expect(committeeAcronym("Ministerial Open Discussion and Events Committee")).toBe("MODEC");
  });

  it("ignores a list entry with no full name", () => {
    expect(committeeCode("Newco Committee", COMMITTEES)).toBe("NC");
  });
});
