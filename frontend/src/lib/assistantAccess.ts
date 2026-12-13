// Connecting an AI assistant by signing it in (OAuth): the address people paste into Claude, what the
// consent screen reads from the address, and how a connection is described. All pure, so they can be tested
// without a browser. The server is the authority on every rule here (apps/accounts/oauth.py); these only
// give a quicker, friendlier answer and the right words.
import type { AccessKeyStatus, AssistantConnection } from "@/api/types";
import { formatDate } from "./format";
import { MCP_PATH, lastUsedLabel } from "./accessKeys";

/** Where a person adds a custom connector in Claude. A page of Anthropic's, which can move: the tutorial says so. */
export const CLAUDE_CONNECTORS_URL = "https://claude.ai/settings/connectors";
/** The tutorial page, which the server's OAuth metadata also names as its documentation. */
export const TUTORIAL_PATH = "/settings/assistant-tutorial";
/** Mirrors MAX_ACTIVE_CONNECTIONS in backend/apps/accounts/oauth.py. */
export const MAX_CONNECTIONS = 10;

/**
 * The fields an assistant puts in the address it sends the person to. Mirrors REQUEST_FIELDS in
 * backend/apps/accounts/oauth_api.py: the consent page copies exactly these to the server, which checks them
 * all; anything else in the address is left behind.
 */
export const AUTHORIZE_FIELDS = [
  "client_id",
  "redirect_uri",
  "response_type",
  "scope",
  "state",
  "code_challenge",
  "code_challenge_method",
  "resource",
] as const;

export type AuthorizeParams = Partial<Record<(typeof AUTHORIZE_FIELDS)[number], string>>;

/** The OAuth request in a page address: the known fields, each as it was sent (the first if repeated). */
export function authorizeParams(search: string | URLSearchParams): AuthorizeParams {
  const params = typeof search === "string" ? new URLSearchParams(search) : search;
  const found: AuthorizeParams = {};
  for (const field of AUTHORIZE_FIELDS) {
    const value = params.get(field);
    if (value !== null) found[field] = value;
  }
  return found;
}

/** The address that goes into Claude's "Add custom connector" box: `origin` is `window.location.origin`. */
export function connectorAddress(origin: string): string {
  return `${origin.replace(/\/+$/, "")}${MCP_PATH}`;
}

/**
 * True for an address that only this computer can reach (a development site). Claude adds a connector from
 * its own servers, so it cannot reach such an address, and the card says so instead of letting a person
 * wonder why nothing happens.
 */
export function isLocalOrigin(origin: string): boolean {
  let host: string;
  try {
    host = new URL(origin).hostname.toLowerCase();
  } catch {
    return false;
  }
  return (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host === "[::1]" ||
    host === "::1" ||
    /^127(\.\d{1,3}){3}$/.test(host)
  );
}

/** Where the answer goes, said as a person would: "claude.ai", or "an app on this computer". */
export function destinationLabel(details: { redirect_label: string; on_this_computer: boolean }): string {
  return details.on_this_computer
    ? `an app on this computer (${details.redirect_label})`
    : details.redirect_label;
}

/**
 * Whether the role can change anything at all. A role with none of these can only look, whatever is chosen on
 * the consent screen, and the screen says so. Mirrors ACTION_CODES in backend/apps/accounts/oauth.py.
 */
export const CHANGING_PERMISSIONS = ["loans.request", "loans.manage", "storage.request", "storage.manage"];

// --- A connection in the list -------------------------------------------------------------------------

/** Worked out from `expires_at` again here, so a connection that runs out while the page is open shows as ended. */
export function connectionStatus(
  connection: Pick<AssistantConnection, "status" | "expires_at">,
  now: Date = new Date(),
): AccessKeyStatus {
  if (connection.status === "revoked") return "revoked";
  return new Date(connection.expires_at).getTime() <= now.getTime() ? "expired" : "active";
}

export interface ConnectionFact {
  label: "Connected" | "Last used" | "Ends";
  value: string;
}

/** The dates shown for a connection, always in this order with these labels. */
export function connectionFacts(
  connection: Pick<AssistantConnection, "created_at" | "last_used_at" | "expires_at">,
): ConnectionFact[] {
  return [
    { label: "Connected", value: formatDate(connection.created_at) },
    { label: "Last used", value: lastUsedLabel(connection.last_used_at) },
    { label: "Ends", value: formatDate(connection.expires_at) },
  ];
}

/** Said under the list: what "Ends" means, since people do not expect a sign-in to lapse. */
export const CONNECTION_NOTE =
  "A connection ends after 90 days, or sooner if you disconnect it. Sign the assistant in again to carry on.";

/** For the sentence on the consent screen: "until 3 Nov 2026". */
export function endsOn(lastsDays: number, now: Date = new Date()): string {
  const date = new Date(now.getTime());
  date.setDate(date.getDate() + lastsDays);
  return formatDate(date);
}
