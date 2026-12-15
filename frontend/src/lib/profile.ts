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
 * `t.me` link are dropped and a missing `@` is added, but only when what is left looks like a username, so a
 * typo is still reported and never "fixed" into something else. Blank stays blank.
 */
export function normaliseTelegram(value: string): string {
  let handle = value.trim().replace(/^(?:https?:\/\/)?(?:www\.)?t\.me\//i, "");
  if (handle === "") return "";
  if (!handle.startsWith("@") && TELEGRAM_HANDLE.test(`@${handle}`)) handle = `@${handle}`;
  return handle;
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
