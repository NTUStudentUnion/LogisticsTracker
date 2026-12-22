import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  PHONE_MAX_LENGTH,
  TELEGRAM_MAX_LENGTH,
  needsProfileSetup,
  profileSection,
  normaliseTelegram,
  phoneProblem,
  shapeTelegramInput,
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

  it("leaves blank blank, and so is an @ with nothing after it", () => {
    expect(normaliseTelegram("")).toBe("");
    expect(normaliseTelegram("   ")).toBe("");
    expect(normaliseTelegram("@")).toBe("");
    expect(normaliseTelegram(" @@ ")).toBe("");
  });

  it("makes a run of @s at the start one", () => {
    expect(normaliseTelegram("@@example")).toBe("@example");
    expect(normaliseTelegram("@@@example")).toBe("@example");
    // ...but one inside the name is a mistake that stays reported.
    expect(telegramProblem(normaliseTelegram("exa@mple"))).not.toBeNull();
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

describe("shapeTelegramInput", () => {
  const typed = (raw: string, caret?: number) => shapeTelegramInput(raw, caret);

  it("puts the @ in front of the first thing typed", () => {
    expect(typed("e")).toEqual({ value: "@e", caret: 2 });
    expect(typed("example")).toEqual({ value: "@example", caret: 8 });
  });

  it("leaves a handle that is already right alone, with the caret where it was", () => {
    expect(typed("@example", 8)).toEqual({ value: "@example", caret: 8 });
    expect(typed("@example", 4)).toEqual({ value: "@example", caret: 4 });
    expect(typed("@exampl", 3)).toEqual({ value: "@exampl", caret: 3 });
  });

  it("does not let a second @ be typed, wherever it goes", () => {
    // "@exa|mple" with an @ typed at the caret: raw is "@exa@mple" and the caret is after the new @.
    expect(typed("@exa@mple", 5)).toEqual({ value: "@example", caret: 4 });
    expect(typed("@@example", 2)).toEqual({ value: "@example", caret: 1 });
    expect(typed("@example@", 9)).toEqual({ value: "@example", caret: 8 });
  });

  it("drops every @ of a paste", () => {
    expect(typed("@@example")).toEqual({ value: "@example", caret: 8 });
    expect(typed("@@@@")).toEqual({ value: "@", caret: 1 });
    expect(typed("ex@mp@le")).toEqual({ value: "@exmple", caret: 7 });
    expect(typed("@ex@mple", 5)).toEqual({ value: "@exmple", caret: 4 });
  });

  it("keeps the @ in front when something is typed before it", () => {
    // "|@example" with an x typed first.
    expect(typed("x@example", 1)).toEqual({ value: "@xexample", caret: 2 });
  });

  it("restores the @ when it is deleted from a name", () => {
    expect(typed("example", 0)).toEqual({ value: "@example", caret: 1 });
  });

  it("keeps a lone @ (what the box shows when it has focus), and lets the box empty", () => {
    expect(typed("@")).toEqual({ value: "@", caret: 1 });
    expect(typed("")).toEqual({ value: "", caret: 0 });
    expect(typed("   ")).toEqual({ value: "", caret: 0 });
  });

  it("starts at the name: spaces before it are dropped", () => {
    expect(typed(" @ example")).toEqual({ value: "@example", caret: 8 });
    expect(typed("@  ")).toEqual({ value: "@", caret: 1 });
  });

  it("cuts a pasted t.me link down to the username", () => {
    expect(typed("https://t.me/example")).toEqual({ value: "@example", caret: 8 });
    expect(typed("t.me/example")).toEqual({ value: "@example", caret: 8 });
    // pasted into the box that already holds the @ it shows when focused
    expect(typed("@https://t.me/example")).toEqual({ value: "@example", caret: 8 });
    expect(typed("@http://www.t.me/example")).toEqual({ value: "@example", caret: 8 });
  });

  it("does not hide a typo: that is for telegramProblem to report", () => {
    expect(typed("exa mple").value).toBe("@exa mple");
    expect(telegramProblem(typed("exa mple").value)).not.toBeNull();
    expect(typed("1example").value).toBe("@1example");
    expect(telegramProblem(typed("example").value)).toBeNull();
  });

  it("gives what normaliseTelegram gives for any single-@ result", () => {
    for (const text of ["example", "@example", "@@example", "https://t.me/example", "ex@ample"]) {
      expect(normaliseTelegram(shapeTelegramInput(text).value)).toBe(shapeTelegramInput(text).value);
    }
  });
});

describe("the tab of the profile page", () => {
  it("is the one the address asks for, and the details otherwise", () => {
    expect(profileSection("details", false, true)).toBe("details");
    expect(profileSection("telegram", false, true)).toBe("telegram");
    expect(profileSection("assistants", false, false)).toBe("assistants");
    expect(profileSection("nonsense", false, true)).toBe("details");
  });

  it("is Telegram's on the way back from Telegram login, whatever the address asks for", () => {
    expect(profileSection("details", true, true)).toBe("telegram");
    expect(profileSection("assistants", true, true)).toBe("telegram");
  });

  it("is never Telegram's while there is nothing to show there", () => {
    expect(profileSection("telegram", false, false)).toBe("details");
    expect(profileSection("details", true, false)).toBe("details");
  });
});
