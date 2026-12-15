import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  PHONE_MAX_LENGTH,
  TELEGRAM_MAX_LENGTH,
  needsProfileSetup,
  normaliseTelegram,
  phoneProblem,
  telegramProblem,
} from "./profile";

describe("needsProfileSetup", () => {
  it("asks a person who has not been through the welcome step", () => {
    expect(needsProfileSetup({ display_name_confirmed: true, profile_completed: false })).toBe(true);
  });

  it("still asks a person whose name is only a guess, even if the step was marked done", () => {
    expect(needsProfileSetup({ display_name_confirmed: false, profile_completed: true })).toBe(true);
  });

  it("leaves a person who has done both alone", () => {
    expect(needsProfileSetup({ display_name_confirmed: true, profile_completed: true })).toBe(false);
  });

  it("never blocks an account the server says nothing about", () => {
    expect(needsProfileSetup({})).toBe(false);
    expect(needsProfileSetup(null)).toBe(false);
    expect(needsProfileSetup(undefined)).toBe(false);
  });
});

// The same cases as `backend/apps/accounts/tests/test_contacts.py`: the two must agree.
const ACCEPTED = ["@example", "@Example_Name", "@abcde", `@a${"b".repeat(31)}`, "@user_1", "@a1b2c3"];
const REFUSED = [
  "example",
  "@",
  "@abcd",
  `@a${"b".repeat(32)}`,
  "@1example",
  "@_example",
  "@example_",
  "@exa__mple",
  "@exam ple",
  "@exam-ple",
  "@exam.ple",
  "@@example",
  "@exámple",
  " @example",
  "@example ",
  "@example\n",
  "https://t.me/example",
];

describe("telegramProblem", () => {
  it.each(ACCEPTED)("accepts %s", (handle) => {
    expect(telegramProblem(handle)).toBeNull();
  });

  it.each(REFUSED)("refuses %j with a message that says what to type", (handle) => {
    expect(telegramProblem(handle)).toMatch(/@example/);
  });

  it("allows blank: not given", () => {
    expect(telegramProblem("")).toBeNull();
  });
});

describe("normaliseTelegram", () => {
  it("adds the @ people leave off", () => {
    expect(normaliseTelegram("example")).toBe("@example");
    expect(normaliseTelegram("  Example_Name ")).toBe("@Example_Name");
  });

  it("takes the username out of a t.me link", () => {
    expect(normaliseTelegram("https://t.me/example")).toBe("@example");
    expect(normaliseTelegram("http://www.t.me/example")).toBe("@example");
    expect(normaliseTelegram("t.me/example")).toBe("@example");
  });

  it("leaves a handle that is already right alone", () => {
    expect(normaliseTelegram("@example")).toBe("@example");
  });

  it("leaves blank blank", () => {
    expect(normaliseTelegram("")).toBe("");
    expect(normaliseTelegram("   ")).toBe("");
  });

  it("does not turn a typo into something valid: it is still reported", () => {
    for (const typo of ["ab", "exam ple", "1example", "exa__mple", "@example_"]) {
      expect(telegramProblem(normaliseTelegram(typo))).not.toBeNull();
    }
    expect(normaliseTelegram("exam ple")).toBe("exam ple");
  });
});

describe("phoneProblem", () => {
  it("only checks the length: a phone number is free text", () => {
    expect(phoneProblem("+65 9123 4567")).toBeNull();
    expect(phoneProblem("a".repeat(PHONE_MAX_LENGTH))).toBeNull();
    expect(phoneProblem("a".repeat(PHONE_MAX_LENGTH + 1))).toMatch(/40 characters/);
    expect(phoneProblem("")).toBeNull();
  });
});

describe("the limits", () => {
  it("equal the backend's", () => {
    let contacts: string;
    let models: string;
    try {
      contacts = readFileSync(new URL("../../../backend/apps/accounts/contacts.py", import.meta.url), "utf8");
      models = readFileSync(new URL("../../../backend/apps/accounts/models.py", import.meta.url), "utf8");
    } catch {
      return; // backend/ is not mounted (the frontend container): nothing to compare against.
    }
    expect(contacts).toMatch(new RegExp(`^TELEGRAM_MAX_LENGTH = ${TELEGRAM_MAX_LENGTH}\\b`, "m"));
    expect(models).toMatch(new RegExp(`phone = models\\.CharField\\(max_length=${PHONE_MAX_LENGTH}\\b`));
  });

  it("use the same pattern as the backend", () => {
    let contacts: string;
    try {
      contacts = readFileSync(new URL("../../../backend/apps/accounts/contacts.py", import.meta.url), "utf8");
    } catch {
      return;
    }
    // Python writes `@[A-Za-z](?!\w*__)[A-Za-z0-9_]{3,30}[A-Za-z0-9]` inside `re.compile(r"...")`.
    expect(contacts).toContain(String.raw`r"@[A-Za-z](?!\w*__)[A-Za-z0-9_]{3,30}[A-Za-z0-9]"`);
  });
});
