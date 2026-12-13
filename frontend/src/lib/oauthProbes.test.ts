import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { DOCUMENTS, isOAuthProbe, oauthDocumentPath } from "./oauthProbes";

describe("isOAuthProbe", () => {
  it.each([
    "/.well-known/oauth-openid",
    "/.well-known/oauth-authorization-server-extra",
    "/.well-known/oauth-protected-resources",
    "/.well-known/openid-configuration",
    "/.well-known/openid-configuration/extra",
    "/authorize",
    "/token",
    "/register",
  ])("answers %s with a 404", (path) => {
    expect(isOAuthProbe(path)).toBe(true);
  });

  it.each(["/authorize/x", "/token/x", "/register/x", "/token/", "/register/a/b"])(
    "answers anything beneath an endpoint path, as Django does (%s)",
    (path) => {
      expect(isOAuthProbe(path)).toBe(true);
    },
  );

  it.each([
    "/.well-known/OAuth-Something",
    "/.well-known/OpenID-Configuration",
    "/Authorize",
    "/TOKEN",
    "/Register/x",
  ])("does not care about capitals (%s)", (path) => {
    expect(isOAuthProbe(path)).toBe(true);
  });

  it.each([
    "/authorize?client_id=x",
    "/token?a=b/c",
    "/register#frag",
    "/.well-known/oauth-nothing?x=1",
  ])("ignores the query string and fragment (%s)", (target) => {
    expect(isOAuthProbe(target)).toBe(true);
  });

  it.each(["/%61uthorize", "/to%6Ben", "/.well-known/oauth%2Dx"])(
    "reads a percent-encoded path the way Django decodes it (%s)",
    (path) => {
      expect(isOAuthProbe(path)).toBe(true);
    },
  );

  it("takes a malformed escape as it is, without throwing", () => {
    expect(isOAuthProbe("/%E0%A4%A")).toBe(false);
    expect(isOAuthProbe("/authorize%zz")).toBe(false);
  });

  it.each([
    "/",
    "/loans",
    "/loans/42",
    "/settings/profile",
    "/oauth/authorize",
    "/settings/assistant-tutorial",
    "/api/mcp",
    "/api/oauth/token",
    "/api/health",
    "/.well-known/security.txt",
    "/.well-known/oauth",
    "/.well-known/openid",
    "/authorized",
    "/tokens",
    "/registers",
    "/tokenize",
    "/loans/token",
    "/loans/authorize",
    "/assets/register.js",
    "",
  ])("leaves %s to the app", (path) => {
    expect(isOAuthProbe(path)).toBe(false);
  });

  it.each([
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/api/mcp",
    "/.well-known/oauth-authorization-server",
    "/.well-known/OAuth-Authorization-Server",
    "/.well-known/oauth-authorization-server/x",
  ])("does not answer the discovery document %s itself: Django does", (path) => {
    expect(isOAuthProbe(path)).toBe(false);
  });
});

describe("oauthDocumentPath", () => {
  it.each([
    ["/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource"],
    ["/.well-known/oauth-protected-resource/api/mcp", "/.well-known/oauth-protected-resource/api/mcp"],
    ["/.well-known/oauth-authorization-server?x=1", "/.well-known/oauth-authorization-server"],
    ["/.well-known/oauth-%61uthorization-server", "/.well-known/oauth-authorization-server"],
    ["/.well-known/OAuth-Authorization-Server", "/.well-known/OAuth-Authorization-Server"],
  ])("finds the document in %s", (target, path) => {
    expect(oauthDocumentPath(target)).toBe(path);
  });

  it.each([
    "/",
    "/.well-known/oauth-openid",
    "/.well-known/oauth-authorization-server-extra",
    "/.well-known/oauth-protected-resources",
    "/.well-known/openid-configuration",
    "/oauth/authorize",
    "/api/oauth/token",
  ])("finds nothing in %s", (target) => {
    expect(oauthDocumentPath(target)).toBeNull();
  });
});

// The three answerers of these paths are meant to agree. The Caddyfile and Django's module are plain text
// in the repository, so the lists they hold are read out and compared (skipped where `deploy/` and
// `backend/` are not mounted, as in the frontend container).
describe("the other places that answer the same paths", () => {
  const read = (relative: string): string | null => {
    try {
      return readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");
    } catch {
      return null;
    }
  };
  const caddyfile = read("../../../deploy/Caddyfile");
  const django = read("../../../backend/apps/core/spa.py");

  // `@noOAuth { path ...; not path ... }` and `@backend path ...`: the Caddyfile's two matchers. The first
  // lists the probes, less the two documents, which the second sends to Django.
  const words = (text: string | undefined): string[] => text?.trim().split(/\s+/) ?? [];
  const noOAuth = () =>
    /^\s*@noOAuth \{\s*\n\s*path (.+)\n\s*not path (.+)\n\s*\}/m.exec(caddyfile ?? "");
  const caddyPatterns = (): string[] => words(noOAuth()?.[1]);
  const caddyExcluded = (): string[] => words(noOAuth()?.[2]);
  const caddyBackend = (): string[] => words(/^\s*@backend path (.+)$/m.exec(caddyfile ?? "")?.[1]);

  // Caddy's `path` matcher, for the patterns the Caddyfile uses: not case-sensitive, a pattern ending in
  // `*` is a prefix, and any other is the whole path. A bare `/token` therefore does not cover `/token/x`;
  // `/token/*` has to be listed as well. (Checked against a real Caddy: see AGENTS.md, section 13.)
  const caddyMatches = (patterns: string[], path: string): boolean => {
    const lowered = path.toLowerCase();
    return patterns.some((pattern) =>
      pattern.endsWith("*")
        ? lowered.startsWith(pattern.slice(0, -1).toLowerCase())
        : lowered === pattern.toLowerCase(),
    );
  };

  it.skipIf(caddyfile === null)("names in Caddy's @noOAuth matcher what this module answers", () => {
    expect(caddyPatterns()).toEqual([
      "/.well-known/oauth-*",
      "/.well-known/openid-configuration*",
      "/authorize",
      "/authorize/*",
      "/token",
      "/token/*",
      "/register",
      "/register/*",
    ]);
    expect(caddyExcluded()).toEqual(DOCUMENTS.flatMap((document) => [document, `${document}/*`]));
  });

  it.skipIf(caddyfile === null)("sends the two documents to Django in Caddy's @backend matcher", () => {
    for (const document of DOCUMENTS) {
      expect(caddyBackend()).toContain(document);
      expect(caddyBackend()).toContain(`${document}/*`);
    }
  });

  // The matcher itself, path by path, not only the list: what Caddy 404s must be what this module says is a
  // probe, including everything beneath an endpoint path, and the look-alikes must stay with the app.
  it
    .skipIf(caddyfile === null)
    .each([
      "/.well-known/oauth-protected-resource",
      "/.well-known/oauth-protected-resource/api/mcp",
      "/.well-known/oauth-authorization-server",
      "/.well-known/openid-configuration",
      "/.well-known/openid-configuration/extra",
      "/.well-known/OAuth-Authorization-Server",
      "/.well-known/oauth-openid",
      "/.well-known/oauth-authorization-server-extra",
      "/.well-known/oauth-protected-resources",
      "/oauth/authorize",
      "/api/oauth/token",
      "/authorize",
      "/authorize/x/y",
      "/Authorize/",
      "/token",
      "/token/",
      "/token/x",
      "/TOKEN/x",
      "/register",
      "/register/x",
      "/Register/a/b",
      "/",
      "/loans/42",
      "/api/mcp",
      "/api/token",
      "/.well-known/security.txt",
      "/.well-known/oauth",
      "/authorized",
      "/tokens",
      "/registers",
      "/tokenize",
      "/loans/token",
      "/loans/authorize",
      "/assets/register.js",
    ])("Caddy and this module agree about %s", (path) => {
    const probe = caddyMatches(caddyPatterns(), path) && !caddyMatches(caddyExcluded(), path);
    expect(probe).toBe(isOAuthProbe(path));
    // ...and Caddy sends exactly the documents to Django (the other backend paths are Django's own).
    expect(caddyMatches(caddyBackend(), path)).toBe(
      oauthDocumentPath(path) !== null || path.startsWith("/api/"),
    );
  });

  it.skipIf(django === null)("lists in Django's classifier what this module answers", () => {
    const starts = /NO_OAUTH_STARTS = \(([^)]*)\)/.exec(django ?? "")?.[1];
    const paths = /NO_OAUTH_PATHS = \(([^)]*)\)/.exec(django ?? "")?.[1];
    const quoted = (text: string | undefined) => [...(text ?? "").matchAll(/"([^"]+)"/g)].map((m) => m[1]);
    expect(quoted(starts)).toEqual(["/.well-known/oauth-", "/.well-known/openid-configuration"]);
    expect(quoted(paths)).toEqual(["/authorize", "/token", "/register"]);
    // The two documents are backend prefixes there, which `classify` checks before the probes.
    const backend = /BACKEND_PREFIXES = \(([^)]*)\)/.exec(django ?? "")?.[1];
    for (const document of DOCUMENTS) expect(quoted(backend)).toContain(document);
  });
});
