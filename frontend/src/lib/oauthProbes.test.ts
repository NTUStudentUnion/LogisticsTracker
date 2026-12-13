import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { isOAuthProbe } from "./oauthProbes";

describe("isOAuthProbe", () => {
  it.each([
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/api/mcp",
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-authorization-server/x",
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
    "/.well-known/OAuth-Authorization-Server",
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
    "/.well-known/oauth-protected-resource?x=1",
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
    "/api/mcp",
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

  it.skipIf(caddyfile === null)("names in Caddy's @noOAuth matcher what this module answers", () => {
    const matcher = /@noOAuth path (.+)/
      .exec(caddyfile ?? "")?.[1]
      .trim()
      .split(/\s+/);
    expect(matcher).toEqual([
      "/.well-known/oauth-*",
      "/.well-known/openid-configuration*",
      "/authorize",
      "/token",
      "/register",
    ]);
    for (const entry of matcher ?? []) {
      expect(isOAuthProbe(entry.replace("*", ""))).toBe(true);
    }
  });

  it.skipIf(django === null)("lists in Django's classifier what this module answers", () => {
    const starts = /NO_OAUTH_STARTS = \(([^)]*)\)/.exec(django ?? "")?.[1];
    const paths = /NO_OAUTH_PATHS = \(([^)]*)\)/.exec(django ?? "")?.[1];
    const quoted = (text: string | undefined) => [...(text ?? "").matchAll(/"([^"]+)"/g)].map((m) => m[1]);
    expect(quoted(starts)).toEqual(["/.well-known/oauth-", "/.well-known/openid-configuration"]);
    expect(quoted(paths)).toEqual(["/authorize", "/token", "/register"]);
  });
});
