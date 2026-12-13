// The paths where an MCP client looks for OAuth when it is refused with a 401: the discovery documents
// and the default endpoints. This server does no OAuth (an assistant is given an access key to send as a
// header), so every one of them must be a plain 404. The single-page-app fallback would otherwise answer
// each with index.html and a 200, which a client reads as broken metadata and fails with a baffling error.
//
// Three places answer these paths and must agree: Caddy in production (`deploy/Caddyfile`, `@noOAuth`),
// Django when it serves the app itself on Cloud Run (`apps/core/spa.py`, `classify`), and the Vite dev
// server, which uses this module (`vite.config.ts`). All three answer the same set: matched without
// regard to capitals, after percent-decoding, and for the three endpoint paths also with anything beneath
// them (`/token/x`, which Caddy lists as `/token/*` beside the bare `/token`, because its `path` matcher
// takes a bare path exactly). This module is pure so a test can hold it to the other two: it reads the
// Caddyfile's matcher and Django's lists and compares them, path by path.

/** Prefixes: `/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server`, ... */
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

/** True if a request for `target` (a path with or without a query string) is an OAuth probe. */
export function isOAuthProbe(target: string): boolean {
  const path = decoded(target.split(/[?#]/, 1)[0]).toLowerCase();
  if (PREFIXES.some((prefix) => path.startsWith(prefix))) return true;
  return ENDPOINTS.some((endpoint) => path === endpoint || path.startsWith(`${endpoint}/`));
}
