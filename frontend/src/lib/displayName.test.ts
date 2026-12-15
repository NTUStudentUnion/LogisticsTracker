import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { DISPLAY_NAME_MAX_LENGTH, displayNameProblem, inviteNameHint, needsDisplayName } from "./displayName";

describe("needsDisplayName", () => {
  it("asks only a signed-in person whose name is still a guess", () => {
    expect(needsDisplayName({ display_name_confirmed: false })).toBe(true);
    expect(needsDisplayName({ display_name_confirmed: true })).toBe(false);
    expect(needsDisplayName(null)).toBe(false);
    expect(needsDisplayName(undefined)).toBe(false);
  });

  it("never blocks an account the server says nothing about", () => {
    expect(needsDisplayName({})).toBe(false);
  });
});

describe("displayNameProblem", () => {
  it("accepts a name, trimmed", () => {
    expect(displayNameProblem("  Lim Jia Jun ")).toBeNull();
  });

  it("refuses a blank name", () => {
    expect(displayNameProblem("")).toMatch(/Enter the name/);
    expect(displayNameProblem("   ")).toMatch(/Enter the name/);
  });

  it("refuses a name longer than the column", () => {
    expect(displayNameProblem("a".repeat(DISPLAY_NAME_MAX_LENGTH))).toBeNull();
    expect(displayNameProblem("a".repeat(DISPLAY_NAME_MAX_LENGTH + 1))).toMatch(/120 characters/);
  });
});

describe("inviteNameHint", () => {
  it("says the name is optional when inviting", () => {
    expect(inviteNameHint(null)).toMatch(/^Optional/);
  });

  it("says a guessed name is only a suggestion when editing", () => {
    expect(inviteNameHint({ display_name_confirmed: false })).toMatch(/Suggested from their email/);
    expect(inviteNameHint({ display_name_confirmed: true })).toMatch(/Leave blank/);
  });
});

describe("the limit", () => {
  it("equals the backend's", () => {
    let source: string;
    try {
      source = readFileSync(new URL("../../../backend/apps/accounts/names.py", import.meta.url), "utf8");
    } catch {
      return; // backend/ is not mounted (the frontend container): nothing to compare against.
    }
    expect(source).toMatch(new RegExp(`^MAX_LENGTH = ${DISPLAY_NAME_MAX_LENGTH}$`, "m"));
  });
});
