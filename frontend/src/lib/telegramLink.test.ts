import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  ACCESS_CHOICES,
  ALLOW_MESSAGES_STEP,
  CODE_LENGTH,
  CODE_LIFETIME_MINUTES,
  GENERIC_REASON,
  INITIAL_FLOW,
  REASON_MESSAGES,
  accountName,
  atName,
  botAddress,
  canLink,
  cleanCode,
  codeProblem,
  confirmCopy,
  expiresLabel,
  groupCode,
  handleChoiceCopy,
  handleChosenMessage,
  handleLine,
  handleShownAsVerified,
  linkedHandleNote,
  linkedSummary,
  mustStartAgain,
  nextFlow,
  readReturn,
  reasonMessage,
  returnNotice,
  safeWebAddress,
  shapeCodeInput,
  withoutReturn,
  type LinkFlow,
} from "./telegramLink";

describe("the code", () => {
  it("keeps the digits, whatever they were typed with", () => {
    expect(cleanCode("12345678")).toBe("12345678");
    expect(cleanCode("1234 5678")).toBe("12345678");
    expect(cleanCode("1234-5678")).toBe("12345678");
    expect(cleanCode(" 1234  5678 ")).toBe("12345678");
    expect(cleanCode("code: 1234\u00a05678")).toBe("12345678");
  });

  it("drops everything past the eighth digit", () => {
    expect(cleanCode("1234567890")).toBe("12345678");
    expect(CODE_LENGTH).toBe(8);
  });

  it("groups four and four, as the bot writes it", () => {
    expect(groupCode("12345678")).toBe("1234 5678");
    expect(groupCode("123456")).toBe("1234 56");
    expect(groupCode("1234")).toBe("1234");
    expect(groupCode("12")).toBe("12");
    expect(groupCode("")).toBe("");
  });

  it("shapes what is typed: digits only, grouped", () => {
    expect(shapeCodeInput("1")).toEqual({ value: "1", caret: 1 });
    expect(shapeCodeInput("12345")).toEqual({ value: "1234 5", caret: 6 });
    expect(shapeCodeInput("1234-5678")).toEqual({ value: "1234 5678", caret: 9 });
    expect(shapeCodeInput("12ab34")).toEqual({ value: "1234", caret: 4 });
    expect(shapeCodeInput("")).toEqual({ value: "", caret: 0 });
  });

  it("leaves a typed space for the grouping to put back", () => {
    expect(shapeCodeInput("1234 ")).toEqual({ value: "1234", caret: 4 });
  });

  it("keeps the cursor with the digit it was beside when editing in the middle", () => {
    // "12345678" with a digit typed after the second: "12x345678", cursor after the x (3)
    expect(shapeCodeInput("12x345678", 3)).toEqual({ value: "1234 5678", caret: 2 });
    // after the fourth digit the cursor stays before the space; after the fifth it is past it
    expect(shapeCodeInput("12345678", 4)).toEqual({ value: "1234 5678", caret: 4 });
    expect(shapeCodeInput("12345678", 5)).toEqual({ value: "1234 5678", caret: 6 });
  });

  it("never puts the cursor past the end", () => {
    expect(shapeCodeInput("123", 99).caret).toBe(3);
  });

  it("says what is missing before asking the server", () => {
    expect(codeProblem("")).toMatch(/8-digit code/);
    expect(codeProblem("1234 5")).toBe("The code has 8 digits. You have typed 5.");
    expect(codeProblem("1234 5678")).toBeNull();
    expect(codeProblem("1234-5678")).toBeNull();
  });

  it("knows when a refusal means the person must start again", () => {
    expect(mustStartAgain("challenge_ended")).toBe(true);
    expect(mustStartAgain("no_challenge")).toBe(true);
    expect(mustStartAgain("invalid_code")).toBe(false);
    expect(mustStartAgain("rate_limited")).toBe(false);
    expect(mustStartAgain(undefined)).toBe(false);
  });

  it("tells people how long the code works", () => {
    expect(CODE_LIFETIME_MINUTES).toBe(10);
  });
});

describe("the steps to linking", () => {
  const started = {
    type: "started",
    deepLink: "https://t.me/TestBot?start=abc",
    expiresAt: "2026-12-16T09:00:00",
  } as const;

  it("begins on the first step with nothing started", () => {
    expect(INITIAL_FLOW).toEqual({ step: "choose", started: null });
    expect(canLink(INITIAL_FLOW)).toBe(false);
  });

  it("remembers the link that was started, and stays on the first step", () => {
    const flow = nextFlow(INITIAL_FLOW, started);
    expect(flow).toEqual({
      step: "choose",
      started: { deepLink: "https://t.me/TestBot?start=abc", expiresAt: "2026-12-16T09:00:00" },
    });
    expect(canLink(flow)).toBe(false);
  });

  it("shows the account a code belongs to before anything can be linked", () => {
    const flow = nextFlow(INITIAL_FLOW, { type: "verified", username: "someone" });
    expect(flow).toEqual({ step: "confirm", username: "someone" });
    expect(canLink(flow)).toBe(true);
  });

  it("cannot link from any step but the confirmation", () => {
    const steps: LinkFlow[] = [INITIAL_FLOW, nextFlow(INITIAL_FLOW, started)];
    for (const step of steps) expect(canLink(step)).toBe(false);
  });

  it("is the only way in: a start, a cancel or an end never reaches the confirmation", () => {
    for (const event of [started, { type: "cancelled" }, { type: "ended" }] as const) {
      expect(canLink(nextFlow(INITIAL_FLOW, event))).toBe(false);
      expect(canLink(nextFlow(nextFlow(INITIAL_FLOW, started), event))).toBe(false);
    }
  });

  it("goes back to the start when the person cancels", () => {
    const confirming = nextFlow(INITIAL_FLOW, { type: "verified", username: "someone" });
    const flow = nextFlow(confirming, { type: "cancelled" });
    expect(flow).toEqual(INITIAL_FLOW);
    expect(canLink(flow)).toBe(false);
  });

  it("goes back to the start when the server ends the code, from either step", () => {
    const confirming = nextFlow(INITIAL_FLOW, { type: "verified", username: "someone" });
    expect(nextFlow(confirming, { type: "ended" })).toEqual(INITIAL_FLOW);
    expect(nextFlow(nextFlow(INITIAL_FLOW, started), { type: "ended" })).toEqual(INITIAL_FLOW);
  });

  it("ignores events that are out of order, so a late reply cannot move the person", () => {
    const confirming = nextFlow(INITIAL_FLOW, { type: "verified", username: "someone" });
    expect(nextFlow(confirming, started)).toBe(confirming);
    expect(nextFlow(confirming, { type: "verified", username: "someone-else" })).toBe(confirming);
    const waiting = nextFlow(INITIAL_FLOW, started);
    expect(nextFlow(waiting, { type: "cancelled" })).toBe(waiting);
  });

  it("allows a code with no username to be confirmed too", () => {
    const flow = nextFlow(INITIAL_FLOW, { type: "verified", username: "" });
    expect(canLink(flow)).toBe(true);
  });
});

describe("naming the account", () => {
  it("puts one @ in front of a username", () => {
    expect(atName("example")).toBe("@example");
    expect(atName("@example")).toBe("@example");
    expect(atName("@@example")).toBe("@example");
    expect(atName("")).toBe("");
    expect(atName("  ")).toBe("");
  });

  it("describes an account with no username in words", () => {
    expect(accountName("example")).toBe("@example");
    expect(accountName("")).toBe("a Telegram account with no username");
  });

  it("asks the question with the account's name in it", () => {
    const copy = confirmCopy("example");
    expect(copy.title).toBe("Link @example to your account?");
    expect(copy.body).toContain("@example");
    expect(copy.caution).toMatch(/Cancel/);
  });

  it("asks about an account with no username without an empty @", () => {
    const copy = confirmCopy("");
    expect(copy.title).toBe("Link this Telegram account to your account?");
    expect(copy.body).toContain("a Telegram account with no username");
    expect(copy.title + copy.body).not.toContain("@");
  });
});

describe("the handle on the profile", () => {
  it("says it matches when verified", () => {
    expect(handleLine("verified", "@example", "example")).toBe(
      "Your profile’s Telegram handle, @example, matches this account.",
    );
  });

  it("says why it is not verified when the account has no username", () => {
    expect(handleLine("unverified", "@typed", "")).toContain("no username to check it against");
  });

  it("names both handles when they differ", () => {
    expect(handleLine("mismatch", "@typed", "real")).toBe(
      "Your profile says @typed, but this Telegram account is @real, so your handle shows as not verified.",
    );
  });

  it("says nothing when there is no handle", () => {
    expect(handleLine("none", "", "real")).toBeNull();
  });

  it("asks which to use, with both handles on the buttons", () => {
    expect(handleChoiceCopy("@typed", "real")).toEqual({
      question: "Your profile says @typed. This Telegram account is @real. Which should we use?",
      useLabel: "Use @real",
      keepLabel: "Keep @typed",
      keepNote: "A handle you keep stays as you typed it, and shows as not verified.",
    });
  });

  it("words what linking did to the handle", () => {
    expect(linkedHandleNote("filled", "@real")).toBe("We filled in your Telegram handle: @real");
    expect(linkedHandleNote("matches", "@real")).toMatch(/verified/);
    expect(linkedHandleNote("none", "@typed")).toMatch(/no username/);
  });

  it("leaves a mismatch to the question, not a note", () => {
    expect(linkedHandleNote("mismatch", "@typed")).toBeNull();
  });

  it("confirms the choice that was made", () => {
    expect(handleChosenMessage("telegram", "@typed", "real")).toBe("Your Telegram handle is now @real.");
    expect(handleChosenMessage("keep", "@typed", "real")).toBe("Kept @typed. It shows as not verified.");
  });

  it("shows the Verified badge only while the box still holds the verified handle", () => {
    const verified = { handle: "@Example", handle_state: "verified" } as const;
    expect(handleShownAsVerified(verified, "@Example")).toBe(true);
    expect(handleShownAsVerified(verified, "@example")).toBe(true); // capitals do not matter to Telegram
    expect(handleShownAsVerified(verified, "example")).toBe(true); // the @ is added on saving
    expect(handleShownAsVerified(verified, "@someone_else")).toBe(false); // edited, not yet saved
    expect(handleShownAsVerified(verified, "")).toBe(false);
  });

  it("never shows it for a handle that is not verified, or before the status is known", () => {
    expect(handleShownAsVerified({ handle: "@typed", handle_state: "mismatch" }, "@typed")).toBe(false);
    expect(handleShownAsVerified({ handle: "@typed", handle_state: "unverified" }, "@typed")).toBe(false);
    expect(handleShownAsVerified({ handle: "", handle_state: "none" }, "")).toBe(false);
    expect(handleShownAsVerified(undefined, "@typed")).toBe(false);
  });
});

describe("the linked account's summary", () => {
  it("says when and how", () => {
    expect(linkedSummary({ linked_at: "2026-12-16T12:00:00", method: "oauth" })).toBe(
      "Linked on 16 Dec 2026, with Telegram login.",
    );
    expect(linkedSummary({ linked_at: "2026-12-16T12:00:00", method: "otp_site" })).toBe(
      "Linked on 16 Dec 2026, with a code from the bot.",
    );
    expect(linkedSummary({ linked_at: "2026-12-16T12:00:00", method: "otp_bot" })).toBe(
      "Linked on 16 Dec 2026, with a code from the bot.",
    );
  });

  it("gives the time a started link runs out, or nothing if it cannot be read", () => {
    expect(expiresLabel("2026-12-16T09:00:00")).toBe("until 09:00am");
    expect(expiresLabel("not a time")).toBe("");
  });
});

describe("what the bot may do", () => {
  it("offers read only first, then read and act, with the bot's own words", () => {
    expect(ACCESS_CHOICES.map((choice) => choice.value)).toEqual(["read", "read_write"]);
    expect(ACCESS_CHOICES.map((choice) => choice.label)).toEqual(["Read only", "Read and act"]);
    expect(ACCESS_CHOICES[1]?.description).toContain("confirm each one in Telegram");
  });
});

describe("addresses", () => {
  it("accepts web addresses only", () => {
    expect(safeWebAddress("https://t.me/TestBot?start=abc")).toBe("https://t.me/TestBot?start=abc");
    expect(safeWebAddress("https://oauth.telegram.org/auth?x=1")).toBe("https://oauth.telegram.org/auth?x=1");
    expect(safeWebAddress("http://localhost:8000/x")).toBe("http://localhost:8000/x");
  });

  it.each([
    "javascript:alert(1)",
    "data:text/html,hi",
    "tg://resolve?domain=x",
    "/relative",
    "",
    "not a url",
  ])("refuses %j", (address) => {
    expect(safeWebAddress(address)).toBeNull();
  });

  it("makes the bot's address from its username, and nothing from anything else", () => {
    expect(botAddress("TestBot")).toBe("https://t.me/TestBot");
    expect(botAddress("@TestBot")).toBe("https://t.me/TestBot");
    expect(botAddress("")).toBeNull();
    expect(botAddress("bad name")).toBeNull();
    expect(botAddress("a/b")).toBeNull();
    expect(botAddress("x".repeat(33))).toBeNull();
  });
});

describe("coming back from Telegram login", () => {
  it("reads each outcome the server sends", () => {
    expect(readReturn("?telegram=linked")).toEqual({ outcome: "linked" });
    expect(readReturn("?telegram=mismatch")).toEqual({ outcome: "mismatch" });
    expect(readReturn("?telegram=error&reason=declined")).toEqual({ outcome: "error", reason: "declined" });
    expect(readReturn(new URLSearchParams("telegram=error&reason=expired"))).toEqual({
      outcome: "error",
      reason: "expired",
    });
  });

  it("finds nothing in an ordinary address, or one it does not know", () => {
    expect(readReturn("")).toBeNull();
    expect(readReturn("?foo=bar")).toBeNull();
    expect(readReturn("?telegram=")).toBeNull();
    expect(readReturn("?telegram=hacked")).toBeNull();
    expect(readReturn("?telegram=LINKED")).toBeNull();
  });

  it("drops a reason that is not a short slug, so its words are never shown", () => {
    expect(readReturn("?telegram=error")).toEqual({ outcome: "error", reason: "" });
    expect(readReturn("?telegram=error&reason=<script>alert(1)</script>")).toEqual({
      outcome: "error",
      reason: "",
    });
    expect(readReturn(`?telegram=error&reason=${"a".repeat(41)}`)).toEqual({ outcome: "error", reason: "" });
    expect(readReturn("?telegram=error&reason=Expired")).toEqual({ outcome: "error", reason: "" });
  });

  it("takes only its own parameters out of the address", () => {
    const params = new URLSearchParams("telegram=error&reason=expired&tab=2");
    const cleaned = withoutReturn(params);
    expect(cleaned.toString()).toBe("tab=2");
    expect(params.toString()).toBe("telegram=error&reason=expired&tab=2"); // the original is not changed
    expect(readReturn(cleaned)).toBeNull(); // so it is not read again
  });

  it("has words for every reason the server gives", () => {
    const slugs = [
      "expired",
      "bad_state",
      "declined",
      "provider_error",
      "exchange_failed",
      "keys_unavailable",
      "bad_token",
      "no_account_id",
      "telegram_taken",
      "linked",
      "inactive",
      "not_set_up",
    ];
    expect(Object.keys(REASON_MESSAGES).sort()).toEqual([...slugs].sort());
    for (const slug of slugs) {
      const text = reasonMessage(slug);
      expect(text).not.toBe(GENERIC_REASON);
      expect(text).toMatch(/[.]$/);
      expect(text).not.toMatch(/_/); // no slug leaks into a sentence
    }
  });

  it("does not tell the person they declined when Telegram itself reported a problem", () => {
    const text = reasonMessage("provider_error");
    expect(text).not.toBe(reasonMessage("declined"));
    expect(text).not.toMatch(/you chose|declined/i);
    expect(text).toMatch(/not something you did/);
    expect(text).toMatch(/try again/);
    expect(text).toMatch(/Operations Support Committee/); // the full name in a sentence, never "Operations Committee"
  });

  it("uses the generic sentence for a reason it does not know", () => {
    expect(reasonMessage("")).toBe(GENERIC_REASON);
    expect(reasonMessage("something_new")).toBe(GENERIC_REASON);
    expect(reasonMessage("__proto__")).toBe(GENERIC_REASON);
    expect(reasonMessage("constructor")).toBe(GENERIC_REASON);
  });

  it("uses the words of the British English house style", () => {
    for (const text of [...Object.values(REASON_MESSAGES), GENERIC_REASON]) {
      expect(text).not.toMatch(/\b(color|authorize|organization)\b/i);
    }
  });

  it("tells a success only when the status says Telegram is linked", () => {
    expect(returnNotice({ outcome: "linked" }, true)).toEqual({
      tone: "success",
      text: "Telegram is linked to your account.",
    });
    expect(returnNotice({ outcome: "linked" }, false)).toBeNull(); // a hand-typed address claims nothing
    expect(returnNotice({ outcome: "mismatch" }, false)).toBeNull();
  });

  it("says a mismatch worked, and that a choice follows", () => {
    const notice = returnNotice({ outcome: "mismatch" }, true);
    expect(notice?.tone).toBe("success");
    expect(notice?.text).toMatch(/choose which to use/);
  });

  it("always says an error, whether or not anything is linked", () => {
    for (const linked of [true, false]) {
      expect(returnNotice({ outcome: "error", reason: "declined" }, linked)).toEqual({
        tone: "error",
        text: REASON_MESSAGES.declined,
      });
    }
    expect(returnNotice({ outcome: "error", reason: "" }, false)).toEqual({
      tone: "error",
      text: GENERIC_REASON,
    });
  });
});

describe("the step before Telegram login", () => {
  const picture = readFileSync(
    fileURLToPath(new URL("../assets/telegram/allow-messages.png", import.meta.url)),
  );

  it("names the switch as Telegram's own screen does, and says to press its Log in button", () => {
    expect(ALLOW_MESSAGES_STEP.intro).toContain("Allow Messages");
    expect(ALLOW_MESSAGES_STEP.intro).toContain("Log in");
    expect(ALLOW_MESSAGES_STEP.alt).toContain("Allow Messages");
  });

  it("says what happens if the switch is left off, and what to do then", () => {
    expect(ALLOW_MESSAGES_STEP.why).toMatch(/Start/);
    expect(ALLOW_MESSAGES_STEP.why).toMatch(/cannot message you/);
  });

  it("describes the picture for a screen reader without calling it an image, and captions it", () => {
    expect(ALLOW_MESSAGES_STEP.alt.length).toBeGreaterThan(40);
    expect(ALLOW_MESSAGES_STEP.alt).not.toMatch(/^(image|picture|screenshot) of/i);
    expect(ALLOW_MESSAGES_STEP.caption.length).toBeGreaterThan(10);
  });

  it("uses the words of the British English house style", () => {
    for (const text of Object.values(ALLOW_MESSAGES_STEP)) {
      expect(text).not.toMatch(/\b(color|authorize|organization)\b/i);
    }
  });

  it("has its picture committed, as a PNG cropped to the one row that matters", () => {
    expect(picture.subarray(1, 4).toString("ascii")).toBe("PNG");
    // The width and height are in the header's first chunk. A full screenshot of Telegram's screen is
    // about 770 pixels tall and shows the person's device and address; this one stops after the row.
    const width = picture.readUInt32BE(16);
    const height = picture.readUInt32BE(20);
    expect(width).toBeGreaterThan(200);
    expect(height).toBeLessThan(250);
  });
});
