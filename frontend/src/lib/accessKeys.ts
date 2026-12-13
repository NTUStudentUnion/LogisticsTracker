// AI assistant access keys (personal access tokens): the limits the server enforces, what a key's access
// and status are called, and the setup snippets people paste into their assistant. All pure, so they can
// be tested without a browser. The server is the authority on every rule here; these only give a quicker,
// friendlier answer and the right words.
import type { AccessKey, AccessKeyScope, AccessKeyStatus, KeyExpiryDays } from "@/api/types";
import { formatDate, formatDateTime } from "./format";

/** Mirrors TOKEN_PREFIX in backend/apps/accounts/tokens.py: every key starts with this. */
export const KEY_PREFIX = "lt_pat_";
/** Mirrors MAX_ACTIVE_TOKENS and TOKEN_NAME_MAX_LENGTH in backend/apps/accounts/services.py. */
export const MAX_ACTIVE_KEYS = 10;
export const KEY_NAME_MAX_LENGTH = 60;

/**
 * Mirrors LAST_USED_RESOLUTION in backend/apps/accounts/services.py: the server notes that a key was used
 * at most once in this long (and the very first use at once). Asking for the list more often than this
 * would only repeat the answer, so it is also how often the list is fetched again while the page is open.
 */
export const LAST_USED_RESOLUTION_MS = 60_000;
export const KEY_LIST_REFRESH_MS = LAST_USED_RESOLUTION_MS;
/** Said under the list, so "Never" or an old time beside a key that was just used is not a surprise. */
export const LAST_USED_NOTE =
  "“Last used” is recorded at most once a minute, and this list checks again about once a minute, so a key you have just used can take a short while to show here.";

/** The name the assistant's setup gives this server, and where the endpoint lives on the site. */
export const MCP_SERVER_NAME = "logistics-tracker";
export const MCP_PATH = "/api/mcp";

// --- What a key can be ---------------------------------------------------------------------------------

export const DEFAULT_SCOPE: AccessKeyScope = "read";
export const DEFAULT_EXPIRY_DAYS: KeyExpiryDays = 90;

/** The lifetimes the server offers. There is no key that never expires. */
export const EXPIRY_CHOICES: readonly { days: KeyExpiryDays; label: string }[] = [
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
  { days: 365, label: "365 days" },
];

export const SCOPE_CHOICES: readonly { value: AccessKeyScope; label: string; description: string }[] = [
  {
    value: "read",
    label: "Read only",
    description:
      "The assistant can look things up: equipment, loans, storage and the dashboard. It cannot change anything. What it looks up, including names, emails and phone numbers your role can see, is sent to the AI service it runs on.",
  },
  {
    value: "read_write",
    label: "Read and act",
    description:
      "The assistant can also do what your role allows in the tracker: request loans and storage, and, for staff, approve, reject, hand over and record returns.",
  },
];

/**
 * Whether closing the "your new key" panel should ask first. The key is shown once and cannot be looked up
 * again, so closing it before it has been copied (Escape, the Close button or Done) would leave a key that
 * counts towards the limit of {@link MAX_ACTIVE_KEYS} and that nobody has. A key that has been copied, by
 * any copy button or by hand, closes straight away.
 */
export function warnBeforeClosing(state: { keyShown: boolean; copied: boolean }): boolean {
  return state.keyShown && !state.copied;
}

export function scopeLabel(scope: AccessKeyScope): string {
  return SCOPE_CHOICES.find((choice) => choice.value === scope)?.label ?? scope;
}

/** The day a key made at `now` stops working. (Local calendar days, the same as the date the page shows.) */
export function expiryDate(days: number, now: Date = new Date()): Date {
  const date = new Date(now.getTime());
  date.setDate(date.getDate() + days);
  return date;
}

// --- Status --------------------------------------------------------------------------------------------

const STATUS_LABELS: Record<AccessKeyStatus, string> = {
  active: "Active",
  expired: "Expired",
  revoked: "Revoked",
};

export function statusLabel(status: AccessKeyStatus): string {
  return STATUS_LABELS[status];
}

/**
 * Revoked beats expired, and expired beats active, the same order the server uses. The list is worked out
 * again here rather than trusting `status` alone, so a key that runs out while the page is open shows as
 * expired at once and stops counting towards the limit.
 */
export function keyStatus(
  key: Pick<AccessKey, "revoked_at" | "expires_at">,
  now: Date = new Date(),
): AccessKeyStatus {
  if (key.revoked_at) return "revoked";
  return new Date(key.expires_at).getTime() <= now.getTime() ? "expired" : "active";
}

/** How many of these keys still work, which is what the limit of {@link MAX_ACTIVE_KEYS} counts. */
export function activeKeyCount(
  keys: readonly Pick<AccessKey, "revoked_at" | "expires_at">[],
  now: Date = new Date(),
): number {
  return keys.filter((key) => keyStatus(key, now) === "active").length;
}

export function atKeyLimit(
  keys: readonly Pick<AccessKey, "revoked_at" | "expires_at">[],
  now: Date = new Date(),
) {
  return activeKeyCount(keys, now) >= MAX_ACTIVE_KEYS;
}

/** "Never" for a key nothing has used yet, otherwise "3 Nov 2020, 08:30am". */
export function lastUsedLabel(value: string | null | undefined): string {
  return value ? formatDateTime(value) : "Never";
}

/** One labelled date in a key's row, such as "Expires" and "3 Nov 2026". */
export interface KeyFact {
  label: "Created" | "Last used" | "Expires" | "Revoked";
  value: string;
}

/**
 * The dates shown for a key, in a fixed order with fixed labels: Created, Last used and Expires for every
 * key, and Revoked as well once it has been. A revoked key keeps its expiry, which is still true and still
 * tells a person how long they had meant it to last, so a column never changes meaning from row to row.
 * (The label is "Expires" even after the date has passed: the Expired badge says that it has.)
 */
export function keyFacts(
  key: Pick<AccessKey, "created_at" | "last_used_at" | "expires_at" | "revoked_at">,
): KeyFact[] {
  const facts: KeyFact[] = [
    { label: "Created", value: formatDate(key.created_at) },
    { label: "Last used", value: lastUsedLabel(key.last_used_at) },
    { label: "Expires", value: formatDate(key.expires_at) },
  ];
  if (key.revoked_at) facts.push({ label: "Revoked", value: formatDate(key.revoked_at) });
  return facts;
}

/** The non-secret start of a key, so a person can tell their keys apart: "lt_pat_AbCd1234…". */
export function displayPrefix(prefix: string): string {
  return `${KEY_PREFIX}${prefix}…`;
}

// --- The name ------------------------------------------------------------------------------------------

/** Why this name will not do, in plain words, or null when it is fine. */
export function keyNameProblem(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return "Give the key a name so you can recognise it later.";
  if (trimmed.length > KEY_NAME_MAX_LENGTH) {
    return `Keep the key's name to ${KEY_NAME_MAX_LENGTH} characters or fewer.`;
  }
  if (trimmed.includes(KEY_PREFIX)) {
    return "That looks like the key itself. Name it after where it is used, such as 'Laptop assistant'.";
  }
  return null;
}

// --- Setup snippets ------------------------------------------------------------------------------------

/** The address of the endpoint on this site: `origin` is `window.location.origin`. */
export function mcpUrl(origin: string): string {
  return `${origin.replace(/\/+$/, "")}${MCP_PATH}`;
}

/** `value` as one word for a POSIX shell: left alone when it is plainly safe, otherwise in single quotes. */
export function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_@%+=:,./-]+$/.test(value)) return value;
  return `'${value.replaceAll("'", `'\\''`)}'`;
}

const bearer = (key: string) => `Authorization: Bearer ${key}`;

/** The one command that adds this server to Claude Code. */
export function claudeCodeCommand(url: string, key: string): string {
  return `claude mcp add --transport http ${MCP_SERVER_NAME} ${shellQuote(url)} --header ${shellQuote(bearer(key))}`;
}

/**
 * A settings file for editors that take a url and headers. Claude Code's `.mcp.json` and Cursor's
 * `mcp.json` use the `mcpServers` shape; VS Code's `mcp.json` is the same under `servers` instead.
 */
export function jsonConfig(url: string, key: string): string {
  return JSON.stringify(
    { mcpServers: { [MCP_SERVER_NAME]: { type: "http", url, headers: { Authorization: `Bearer ${key}` } } } },
    null,
    2,
  );
}

/** The request that asks the endpoint who the key acts as: one JSON-RPC call to `whoami`. */
const WHOAMI_BODY = JSON.stringify({
  jsonrpc: "2.0",
  id: 1,
  method: "tools/call",
  params: { name: "whoami", arguments: {} },
});

/**
 * One request that asks the endpoint who the key acts as, to prove the key and the address work. It is
 * written for a POSIX shell (macOS, Linux, Git Bash). It does not work in Windows PowerShell, where `curl`
 * is another command, nor in Command Prompt, which does not take single quotes: see
 * {@link powerShellCommand}.
 */
export function curlCommand(url: string, key: string): string {
  return [
    "curl -s",
    shellQuote(url),
    "-H",
    shellQuote(bearer(key)),
    "-H",
    shellQuote("Content-Type: application/json"),
    "-d",
    shellQuote(WHOAMI_BODY),
  ].join(" ");
}

/** `value` as one PowerShell string: in single quotes, so nothing inside is expanded, with a single quote doubled. */
export function powerShellQuote(value: string): string {
  return `'${value.replaceAll("'", "''")}'`;
}

/**
 * The same check as {@link curlCommand} for Windows PowerShell (5.1, which Windows ships, and 7), using
 * `Invoke-RestMethod`. It does not call `curl`, which in Windows PowerShell 5.1 is an alias for another
 * command that takes different options, and it keeps the JSON body as a PowerShell string, so the quotes
 * inside it survive (they are stripped when a native program such as curl.exe is given them).
 */
export function powerShellCommand(url: string, key: string): string {
  return [
    "Invoke-RestMethod -Method Post",
    `-Uri ${powerShellQuote(url)}`,
    `-Headers @{ Authorization = ${powerShellQuote(`Bearer ${key}`)} }`,
    "-ContentType 'application/json'",
    `-Body ${powerShellQuote(WHOAMI_BODY)}`,
    "| ConvertTo-Json -Depth 8",
  ].join(" ");
}
