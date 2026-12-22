/**
 * What a person's profile holds beyond their name, and the welcome step that asks for it.
 *
 * A new account is created with `profile_completed` false. The app then shows the welcome page before
 * anything else (see `pages/WelcomePage.tsx`) until it is saved. Phone and Telegram are asked for there,
 * not demanded: someone with neither is not locked out.
 */

/** Keep equal to `max_length` of `User.phone` in `backend/apps/accounts/models.py`. */
export const PHONE_MAX_LENGTH = 40;

/** Keep equal to `TELEGRAM_MAX_LENGTH` in `backend/apps/accounts/contacts.py`: the `@` and 32 characters. */
export const TELEGRAM_MAX_LENGTH = 33;

export const TELEGRAM_EXAMPLE = "@example";

/** The same rule as `_TELEGRAM_HANDLE` in `backend/apps/accounts/contacts.py` (`\w` is ASCII-only here too). */
const TELEGRAM_HANDLE = /^@[A-Za-z](?!\w*__)[A-Za-z0-9_]{3,30}[A-Za-z0-9]$/;

/** The start of a link to a Telegram account (`https://t.me/example`), which people paste instead of the name. */
const TELEGRAM_LINK = /^(?:https?:\/\/)?(?:www\.)?t\.me\//i;

export const TELEGRAM_HELP =
  "Enter a Telegram username that starts with @, such as @example: 5 to 32 letters, digits or underscores, " +
  "beginning with a letter.";

/**
 * True until the signed-in person has been through the welcome step, which also asks for their name when it
 * is only a guess. Never true for an account the server says nothing about.
 */
export function needsProfileSetup(
  user: { display_name_confirmed?: boolean; profile_completed?: boolean } | null | undefined,
): boolean {
  return !!user && (user.display_name_confirmed === false || user.profile_completed === false);
}

/**
 * A handle the way people actually write it, made into the form the server stores. Surrounding spaces and a
 * `t.me` link are dropped, a run of `@`s at the start becomes one, and a missing `@` is added, but only when
 * what is left looks like a username, so a typo is still reported and never "fixed" into something else.
 * Blank, and an `@` with nothing after it, stay blank.
 */
export function normaliseTelegram(value: string): string {
  let handle = value
    .trim()
    .replace(TELEGRAM_LINK, "")
    .replace(/^@{2,}/, "@");
  if (handle === "" || handle === "@") return "";
  if (!handle.startsWith("@") && TELEGRAM_HANDLE.test(`@${handle}`)) handle = `@${handle}`;
  return handle;
}

/**
 * What the Telegram box holds after each keystroke or paste: the `@` is put in front for the person, and no
 * other `@` can be typed or pasted (a second one is dropped, so `@@example` and `ex@mple` come out as
 * `@example` and `@exmple`). A pasted `t.me` link is cut down to the username. Nothing else is changed: a
 * typo is for `telegramProblem` to report, not for this to hide. `caret` is where the cursor was in `raw`;
 * the result says where it belongs in `value`, so typing or pasting in the middle does not throw it to the
 * end. A lone `@` is kept (it is what the box shows once focused), and the box clears it on leaving.
 */
export function shapeTelegramInput(
  raw: string,
  caret: number = raw.length,
): { value: string; caret: number } {
  const leading = /^[@\s]*/.exec(raw)![0].length;
  const link = TELEGRAM_LINK.exec(raw.slice(leading));
  if (link) {
    raw = raw.slice(leading + link[0].length);
    caret = raw.length;
  }

  let kept = "";
  let keptBeforeCaret = 0;
  for (let index = 0; index < raw.length; index++) {
    const character = raw[index]!;
    if (character === "@" || (kept === "" && /\s/.test(character))) continue;
    kept += character;
    if (index < caret) keptBeforeCaret++;
  }
  if (kept === "") return raw.includes("@") ? { value: "@", caret: 1 } : { value: "", caret: 0 };
  return { value: `@${kept}`, caret: keptBeforeCaret + 1 };
}

/** What is wrong with a Telegram handle (already normalised), in plain words, or null. Blank is fine. */
export function telegramProblem(value: string): string | null {
  if (value === "" || TELEGRAM_HANDLE.test(value)) return null;
  return TELEGRAM_HELP;
}

/** What is wrong with a phone number typed into the box, or null. It is free text: only its length is checked. */
export function phoneProblem(value: string): string | null {
  if (value.trim().length > PHONE_MAX_LENGTH) {
    return `Keep the phone number to ${PHONE_MAX_LENGTH} characters or fewer.`;
  }
  return null;
}

/** The tabs of the Profile page. The chosen one is kept in the address (`?section=telegram`). */
export const PROFILE_SECTIONS = ["details", "telegram", "assistants"] as const;
export type ProfileSection = (typeof PROFILE_SECTIONS)[number];

/**
 * Which tab the Profile page shows. It is the one in the address, with two exceptions: a return from Telegram
 * login is always Telegram's (that is where what happened is said), and Telegram's tab exists only while it has
 * something to show, so an old link to it opens the details instead.
 */
export function profileSection(
  requested: string,
  returningFromTelegram: boolean,
  telegramShown: boolean,
): ProfileSection {
  if (returningFromTelegram && telegramShown) return "telegram";
  if (requested === "telegram") return telegramShown ? "telegram" : "details";
  return requested === "assistants" ? "assistants" : "details";
}
