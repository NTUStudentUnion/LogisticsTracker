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

  it.each(["/authorize?client_id=x", "/token?a=b/c", "/register#frag", "/.well-known/oauth-nothing?x=1"])(
    "ignores the query string and fragment (%s)",
    (target) => {
      expect(isOAuthProbe(target)).toBe(true);
    },
  );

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

// The two answerers of these paths are meant to agree: Django's `classify` in production (`apps/core/spa.py`)
// and this module in the Vite dev server. Django's module is plain text in the repository, so the lists it
// holds are read out and compared with the ones here (skipped where `backend/` is not mounted, as in the
// frontend container); and the table below is the same one `test_spa.py` holds Django to, path by path.
describe("the other place that answers the same paths", () => {
  const read = (relative: string): string | null => {
    try {
      return readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");
    } catch {
      return null;
    }
  };
  const django = read("../../../backend/apps/core/spa.py");

  // Path by path: `true` is a bare 404 (a probe nothing here answers), `false` is left to the app or to the
  // backend (the two documents and `/api/...`). Keep this table equal to `TestWhoAnswersWhichPaths` in
  // `backend/apps/core/tests/test_spa.py`.
  it.each<[string, boolean]>([
    ["/api/mcp", false],
    ["/api/oauth/token", false],
    ["/api/oauth/register", false],
    ["/static/x.css", false],
    ["/healthz", false],
    ["/.well-known/oauth-protected-resource", false],
    ["/.well-known/oauth-protected-resource/api/mcp", false],
    ["/.well-known/oauth-authorization-server", false],
    ["/.well-known/OAuth-Authorization-Server", false],
    ["/.well-known/oauth-openid", true],
    ["/.well-known/oauth-protected-resources", true],
    ["/.well-known/oauth-authorization-server-extra", true],
    ["/.well-known/openid-configuration", true],
    ["/.well-known/openid-configuration/extra", true],
    ["/authorize", true],
    ["/authorize/x/y", true],
    ["/Authorize/", true],
    ["/token", true],
    ["/token/", true],
    ["/token/refresh", true],
    ["/TOKEN/x", true],
    ["/register", true],
    ["/register/x", true],
    ["/Register/a/b", true],
    ["/", false],
    ["/loans/42", false],
    ["/oauth/authorize", false],
    ["/settings/assistant-tutorial", false],
    ["/.well-known/security.txt", false],
    ["/.well-known/oauth", false],
    ["/.well-known/openid", false],
    ["/authorized", false],
    ["/tokens", false],
    ["/registers", false],
    ["/tokenize", false],
    ["/loans/token", false],
    ["/loans/authorize", false],
    ["/assets/register.js", false],
    ["/api/token", false],
  ])("answers %s the way Django does (bare 404: %s)", (path, probe) => {
    expect(isOAuthProbe(path)).toBe(probe);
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
