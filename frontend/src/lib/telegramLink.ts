// Linking a Telegram account (the Profile page's Telegram card): the code a person types, the steps from
// "start" to "linked", what to say when Telegram login sends the browser back, and how to word what linking
// did to the handle typed on the profile. All pure, so it can be tested without a browser. The server is the
// authority on every rule here (apps/telegram/linking.py); these only give a quicker, friendlier answer and
// the right words.
import type {
  TelegramAccess,
  TelegramAccount,
  TelegramHandleResult,
  TelegramHandleState,
  TelegramStatus,
} from "@/api/types";
import { scopeLabel } from "./accessKeys";
import { formatDate, formatTime } from "./format";
import { normaliseTelegram } from "./profile";

/** Mirrors CODE_DIGITS in backend/apps/telegram/codes.py. */
export const CODE_LENGTH = 8;
/** Mirrors CODE_LIFETIME in backend/apps/telegram/linking.py: how long a code (and the link that brings it) works. */
export const CODE_LIFETIME_MINUTES = 10;

// --- The code ------------------------------------------------------------------------------------------

/** The digits of what was typed: spaces, dashes and anything else are dropped, and nothing past the last digit is kept. */
export function cleanCode(typed: string): string {
  return typed.replace(/\D/g, "").slice(0, CODE_LENGTH);
}

/** "12345678" as "1234 5678", the way the bot writes it. Fewer digits are grouped as far as they go. */
export function groupCode(digits: string): string {
  const half = CODE_LENGTH / 2;
  return digits.length > half ? `${digits.slice(0, half)} ${digits.slice(half)}` : digits;
}

/**
 * What the code box holds after each keystroke or paste: the digits, grouped. A space or dash typed or pasted
 * ("1234-5678", "1234 5678") is not kept, because the grouping puts it back. `caret` is where the cursor was in
 * `raw`; the result says where it belongs in `value`, so editing in the middle does not throw it to the end.
 */
export function shapeCodeInput(raw: string, caret: number = raw.length): { value: string; caret: number } {
  const value = groupCode(cleanCode(raw));
  const digitsBefore = cleanCode(raw.slice(0, caret)).length;
  const position = digitsBefore > CODE_LENGTH / 2 ? digitsBefore + 1 : digitsBefore;
  return { value, caret: Math.min(position, value.length) };
}

/** What is wrong with the code typed so far (before asking the server), or null. */
export function codeProblem(typed: string): string | null {
  const digits = cleanCode(typed);
  if (digits.length === 0) return `Enter the ${CODE_LENGTH}-digit code the bot sent you.`;
  if (digits.length < CODE_LENGTH)
    return `The code has ${CODE_LENGTH} digits. You have typed ${digits.length}.`;
  return null;
}

/**
 * Whether a refusal means the code (or the link behind it) is finished, so the person must start again and
 * typing another guess would be pointless: five wrong codes (`challenge_ended`), or nothing was checked yet
 * (`no_challenge`). A wrong code on its own (`invalid_code`) leaves the field to try again.
 */
export function mustStartAgain(code: string | undefined): boolean {
  return code === "challenge_ended" || code === "no_challenge";
}

// --- The steps -----------------------------------------------------------------------------------------

/** A link the person was given to open in Telegram. */
export interface StartedLink {
  deepLink: string;
  expiresAt: string;
}

/**
 * Where the person is on the way to linking. There is no step between typing a code and being linked that the
 * person does not see: a verified code only *shows* which Telegram account it belongs to (`confirm`), and
 * linking happens only from that step, by the person pressing the button there.
 */
export type LinkFlow =
  { step: "choose"; started: StartedLink | null } | { step: "confirm"; username: string };

export type LinkEvent =
  | { type: "started"; deepLink: string; expiresAt: string }
  | { type: "verified"; username: string }
  | { type: "cancelled" }
  | { type: "ended" };

export const INITIAL_FLOW: LinkFlow = { step: "choose", started: null };

/** The next step. Only `verified` leads to `confirm`, and only from the first step; anything out of order is ignored. */
export function nextFlow(flow: LinkFlow, event: LinkEvent): LinkFlow {
  switch (event.type) {
    case "started":
      return flow.step === "choose"
        ? { step: "choose", started: { deepLink: event.deepLink, expiresAt: event.expiresAt } }
        : flow;
    case "verified":
      return flow.step === "choose" ? { step: "confirm", username: event.username } : flow;
    case "cancelled":
      return flow.step === "confirm" ? INITIAL_FLOW : flow;
    case "ended":
      return INITIAL_FLOW;
  }
}

/** True only while the confirmation is on screen: the one place the "Link this account" button may act. */
export function canLink(flow: LinkFlow): boolean {
  return flow.step === "confirm";
}

// --- Words about an account and its handle -------------------------------------------------------------

/** "name" and "@name" are both "@name"; no username is blank. */
export function atName(username: string): string {
  const bare = username.trim().replace(/^@+/, "");
  return bare ? `@${bare}` : "";
}

/** How an account is named in a sentence: "@name", or "a Telegram account with no username". */
export function accountName(username: string): string {
  return atName(username) || "a Telegram account with no username";
}

/** What the confirmation says. Naming the account is the point: it is what protects against a code someone else made. */
export function confirmCopy(username: string): { title: string; body: string; caution: string } {
  const name = atName(username);
  return {
    title: name ? `Link ${name} to your account?` : "Link this Telegram account to your account?",
    body: `The code belongs to ${accountName(username)}. Once it is linked, that Telegram account can use the bot as you.`,
    caution: "If it is not your Telegram account, or you did not ask for the code yourself, choose Cancel.",
  };
}

/** The line about the handle on the profile, for each state it can be in (the choice itself is drawn by the card). */
export function handleLine(state: TelegramHandleState, handle: string, username: string): string | null {
  const typed = atName(handle);
  switch (state) {
    case "verified":
      return `Your profile’s Telegram handle, ${typed}, matches this account.`;
    case "unverified":
      return `Your profile’s Telegram handle, ${typed}, is not verified: this Telegram account has no username to check it against.`;
    case "mismatch":
      return `Your profile says ${typed}, but this Telegram account is ${atName(username)}, so your handle shows as not verified.`;
    case "none":
      return null;
  }
}

/**
 * Whether the Telegram box on the profile should carry the "Verified" badge: the server says the saved handle
 * matches the linked account, and the box still holds that handle. Once the person edits it, it is a different
 * handle that nobody has checked, so the badge goes until it is saved.
 */
export function handleShownAsVerified(
  status: Pick<TelegramStatus, "handle" | "handle_state"> | undefined,
  boxValue: string,
): boolean {
  if (!status || status.handle_state !== "verified") return false;
  return normaliseTelegram(boxValue).toLowerCase() === status.handle.toLowerCase();
}

/** The question asked right after linking when the typed handle and the account's username differ. */
export function handleChoiceCopy(
  handle: string,
  username: string,
): { question: string; useLabel: string; keepLabel: string; keepNote: string } {
  const typed = atName(handle);
  const real = atName(username);
  return {
    question: `Your profile says ${typed}. This Telegram account is ${real}. Which should we use?`,
    useLabel: `Use ${real}`,
    keepLabel: `Keep ${typed}`,
    keepNote: "A handle you keep stays as you typed it, and shows as not verified.",
  };
}

/** The quiet note after linking, for what happened to the typed handle. `mismatch` has none: the card asks instead. */
export function linkedHandleNote(result: TelegramHandleResult, handle: string): string | null {
  switch (result) {
    case "filled":
      return `We filled in your Telegram handle: ${atName(handle)}`;
    case "matches":
      return "Your Telegram handle matches this account, so it shows as verified.";
    case "none":
      return "This Telegram account has no username, so the handle on your profile was left as it is.";
    case "mismatch":
      return null;
  }
}

/** What was chosen about a mismatched handle, for the toast. */
export function handleChosenMessage(choice: "telegram" | "keep", handle: string, username: string): string {
  return choice === "telegram"
    ? `Your Telegram handle is now ${atName(username)}.`
    : `Kept ${atName(handle)}. It shows as not verified.`;
}

/** "Linked on 3 Nov 2026, with Telegram login." for the card. */
export function linkedSummary(account: Pick<TelegramAccount, "linked_at" | "method">): string {
  const how = account.method === "oauth" ? "Telegram login" : "a code from the bot";
  return `Linked on ${formatDate(account.linked_at)}, with ${how}.`;
}

/** "until 08:30am", for how long a started link works. Blank if the time cannot be read. */
export function expiresLabel(expiresAt: string): string {
  const time = formatTime(expiresAt);
  return time ? `until ${time}` : "";
}

// --- What the bot may do -------------------------------------------------------------------------------

export const DEFAULT_ACCESS: TelegramAccess = "read";

export const ACCESS_CHOICES: readonly { value: TelegramAccess; label: string; description: string }[] = [
  {
    value: "read",
    label: scopeLabel("read"),
    description: "The bot can look things up for you: equipment, loans, storage and the dashboard.",
  },
  {
    value: "read_write",
    label: scopeLabel("read_write"),
    description:
      "The bot can also make changes for you, as far as your role allows. It asks you to confirm each one in Telegram.",
  },
];

// --- The step before Telegram login ---------------------------------------------------------------------
/**
 * What the dialog says before the person is sent to Telegram to log in. Telegram's confirmation screen has a
 * switch, **Allow Messages**, that starts off, and nothing the site can send changes that (its documentation
 * names no way to preset it), so the person is told to turn it on. The words in `intro` and `alt` use the
 * label exactly as Telegram's screen shows it, and the picture is `src/assets/telegram/allow-messages.png`.
 * `why` is what happens if the switch stays off: the bot may only message someone who has pressed Start or
 * allowed it here, and the Profile card already says so when a message was refused.
 */
export const ALLOW_MESSAGES_STEP = {
  title: "Before you go to Telegram",
  intro: "Telegram will ask you to confirm the login. Switch on Allow Messages, then press Log in.",
  alt: "Part of Telegram's login screen: a row called Allow Messages with a switch, circled in yellow, that is turned off.",
  caption: "Telegram's own screen. The switch starts off, so turn it on.",
  why: "This lets the bot send you reminders and alerts. If you leave it off you can still link, but open the bot and press Start afterwards, or it cannot message you.",
  proceed: "Continue to Telegram",
} as const;

// --- Addresses -----------------------------------------------------------------------------------------

/** The address as given if it is a web address (http or https), else null: nothing else is ever opened or followed. */
export function safeWebAddress(address: string): string | null {
  try {
    const url = new URL(address);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

/** The bot's page on Telegram, or null if the name the server sent is not a Telegram username. */
export function botAddress(botUsername: string): string | null {
  const name = botUsername.trim().replace(/^@/, "");
  return /^[A-Za-z0-9_]{3,32}$/.test(name) ? `https://t.me/${name}` : null;
}

// --- Coming back from Telegram login -------------------------------------------------------------------

/** The two query parameters the server's return from Telegram login adds to `/settings/profile`. */
export const RETURN_PARAM = "telegram";
export const REASON_PARAM = "reason";

export type TelegramReturn =
  { outcome: "linked" } | { outcome: "mismatch" } | { outcome: "error"; reason: string };

/**
 * The outcome in the address, or null when there is none (or it is not one the server sends: nothing from the
 * address is ever shown as it came). A reason that is not a short lower-case slug is dropped, so the generic
 * words are used.
 */
export function readReturn(search: string | URLSearchParams): TelegramReturn | null {
  const params = typeof search === "string" ? new URLSearchParams(search) : search;
  const outcome = params.get(RETURN_PARAM);
  if (outcome === "linked" || outcome === "mismatch") return { outcome };
  if (outcome !== "error") return null;
  const reason = params.get(REASON_PARAM) ?? "";
  return { outcome: "error", reason: /^[a-z_]{1,40}$/.test(reason) ? reason : "" };
}

/** The same query with the return's parameters removed, and everything else kept. */
export function withoutReturn(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete(RETURN_PARAM);
  next.delete(REASON_PARAM);
  return next;
}

/** Each reason the server gives for a Telegram login that did not link anyone (apps/telegram/oidc.py and linking.py). */
export const REASON_MESSAGES: Readonly<Record<string, string>> = {
  expired: "The Telegram login took too long and has expired. Please start again.",
  bad_state:
    "The Telegram login could not be matched to this visit, so nothing was linked. Please start again from this page.",
  declined: "You chose not to allow access in Telegram, so nothing was linked.",
  provider_error:
    "Telegram reported a problem with the login. This was not something you did, so nothing was linked. Please try again, or tell the Operations Support Committee if it keeps happening.",
  exchange_failed: "Telegram did not complete the login. Please try again in a moment.",
  keys_unavailable:
    "We could not check Telegram’s reply just now, so nothing was linked. Please try again in a moment.",
  bad_token: "Telegram’s reply could not be checked, so nothing was linked. Please try again.",
  no_account_id:
    "Telegram did not say which account you used, so nothing was linked. Please try again, or link with a code instead.",
  telegram_taken:
    "That Telegram account is already linked to someone else. If it should be yours, ask the Operations Support Committee for help.",
  linked: "You already have a Telegram account linked. Unlink it first if you want to link a different one.",
  inactive: "Your tracker account is not active, so nothing was linked.",
  not_set_up: "Linking Telegram is not switched on for this site yet.",
};

export const GENERIC_REASON = "Telegram could not be linked. Please try again, or link with a code instead.";

/** The sentence for a reason slug, with the generic one for a slug that is not known (or none). */
export function reasonMessage(reason: string): string {
  return Object.hasOwn(REASON_MESSAGES, reason) ? REASON_MESSAGES[reason] : GENERIC_REASON;
}

export interface ReturnNotice {
  tone: "success" | "error";
  text: string;
}

/**
 * What to tell the person on coming back. A success is only reported when the status really says Telegram is
 * linked, so a hand-typed `?telegram=linked` cannot claim a link that is not there; an error is always worth
 * saying. A mismatch is told as a success, because the link itself worked: the choice about the handle follows.
 */
export function returnNotice(returned: TelegramReturn, linked: boolean): ReturnNotice | null {
  if (returned.outcome === "error") return { tone: "error", text: reasonMessage(returned.reason) };
  if (!linked) return null;
  return {
    tone: "success",
    text:
      returned.outcome === "mismatch"
        ? "Telegram is linked to your account. The handle on your profile is not the username of that Telegram account, so please choose which to use."
        : "Telegram is linked to your account.",
  };
}
