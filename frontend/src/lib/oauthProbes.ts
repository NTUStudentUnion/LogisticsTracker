// The paths where an MCP client looks for OAuth when it is refused with a 401: the discovery documents
// and the default endpoints. This server's own OAuth is two documents (below), served by Django, and
// `/api/oauth/*` plus the consent page `/oauth/authorize`, which they advertise. Every *other* place a
// client might look must be a plain 404: the single-page-app fallback would otherwise answer each with
// index.html and a 200, which a client reads as broken metadata and fails with a baffling error.
//
// Three places answer these paths and must agree: Caddy in production (`deploy/Caddyfile`, `@noOAuth`
// and `@backend`), Django when it serves the app itself on Cloud Run (`apps/core/spa.py`, `classify`),
// and the Vite dev server, which uses this module (`vite.config.ts`). All three answer the same set:
// matched without regard to capitals, after percent-decoding, and for the three endpoint paths also with
// anything beneath them (`/token/x`, which Caddy lists as `/token/*` beside the bare `/token`, because
// its `path` matcher takes a bare path exactly). This module is pure so a test can hold it to the other
// two: it reads the Caddyfile's matchers and Django's lists and compares them, path by path.

/** The two discovery documents Django serves: they are backend paths, checked before the probes. */
export const DOCUMENTS = [
  "/.well-known/oauth-protected-resource",
  "/.well-known/oauth-authorization-server",
] as const;
/** Prefixes: `/.well-known/oauth-` (less the two documents above), `/.well-known/openid-configuration`. */
const PREFIXES = ["/.well-known/oauth-", "/.well-known/openid-configuration"] as const;
/** Each of these exactly, or with a path beneath it (`/authorized` and `/tokens` are not it). */
const ENDPOINTS = ["/authorize", "/token", "/register"] as const;

function decoded(path: string): string {
  try {
    return decodeURIComponent(path);
  } catch {
    return path; // a malformed escape: match the text as sent
  }
}

function pathOf(target: string): string {
  return decoded(target.split(/[?#]/, 1)[0]);
}

function isDocument(lowered: string): boolean {
  return DOCUMENTS.some((document) => lowered === document || lowered.startsWith(`${document}/`));
}

/**
 * The decoded path of a request for one of the two discovery documents (or anything beneath them), or
 * null. Django answers these, and its router is case-sensitive, so the dev server forwards the exact
 * spelling and answers any other capitalisation with a 404, as Django would.
 */
export function oauthDocumentPath(target: string): string | null {
  const path = pathOf(target);
  return isDocument(path.toLowerCase()) ? path : null;
}

/** True if a request for `target` (a path with or without a query string) is an OAuth probe. */
export function isOAuthProbe(target: string): boolean {
  const path = pathOf(target).toLowerCase();
  if (isDocument(path)) return false; // Django's, checked first (see `classify` in apps/core/spa.py)
  if (PREFIXES.some((prefix) => path.startsWith(prefix))) return true;
  return ENDPOINTS.some((endpoint) => path === endpoint || path.startsWith(`${endpoint}/`));
}
