import { describe, expect, it } from "vitest";
import {
  AUTHORIZE_FIELDS,
  CHANGING_PERMISSIONS,
  CLAUDE_CONNECTORS_URL,
  CONNECTION_NOTE,
  MAX_CONNECTIONS,
  TUTORIAL_PATH,
  authorizeParams,
  connectionFacts,
  connectionStatus,
  connectorAddress,
  destinationLabel,
  endsOn,
  isLocalOrigin,
} from "./assistantAccess";

describe("connectorAddress", () => {
  it("is the site's own address plus the endpoint", () => {
    expect(connectorAddress("https://logistics.example.org")).toBe("https://logistics.example.org/api/mcp");
  });

  it("does not double a trailing slash", () => {
    expect(connectorAddress("https://logistics.example.org/")).toBe("https://logistics.example.org/api/mcp");
  });

  it("keeps a port", () => {
    expect(connectorAddress("http://localhost:5173")).toBe("http://localhost:5173/api/mcp");
  });
});

describe("isLocalOrigin", () => {
  it.each([
    "http://localhost:5173",
    "http://127.0.0.1:8000",
    "http://127.1.2.3",
    "http://app.localhost:3000",
    "http://[::1]:5173",
    "HTTP://LOCALHOST",
  ])("%s is this computer", (origin) => {
    expect(isLocalOrigin(origin)).toBe(true);
  });

  it.each([
    "https://logistics.example.org",
    "https://localhost.example.org",
    "https://notlocalhost.com",
    "http://128.0.0.1",
    "http://1270.0.0.1",
    "not an address",
    "",
  ])("%s is not", (origin) => {
    expect(isLocalOrigin(origin)).toBe(false);
  });
});

describe("authorizeParams", () => {
  it("reads the fields an assistant sends", () => {
    const search =
      "?response_type=code&client_id=abc&redirect_uri=https%3A%2F%2Fclaude.ai%2Fcb&scope=mcp%3Aread+mcp%3Aact&state=s1&code_challenge=c&code_challenge_method=S256&resource=https%3A%2F%2Fx.org%2Fapi%2Fmcp";
    expect(authorizeParams(search)).toEqual({
      response_type: "code",
      client_id: "abc",
      redirect_uri: "https://claude.ai/cb",
      scope: "mcp:read mcp:act",
      state: "s1",
      code_challenge: "c",
      code_challenge_method: "S256",
      resource: "https://x.org/api/mcp",
    });
  });

  it("leaves out what it was not sent, and anything it does not know", () => {
    expect(authorizeParams("?client_id=abc&evil=1&decision=allow&scope_choice=read_write")).toEqual({
      client_id: "abc",
    });
  });

  it("keeps an empty value as it was sent, so the server can say what is wrong", () => {
    expect(authorizeParams("?client_id=&state=")).toEqual({ client_id: "", state: "" });
  });

  it("takes the first when a field is repeated", () => {
    expect(authorizeParams("?client_id=first&client_id=second")).toEqual({ client_id: "first" });
  });

  it("accepts URLSearchParams too", () => {
    expect(authorizeParams(new URLSearchParams({ client_id: "abc" }))).toEqual({ client_id: "abc" });
  });

  it("names the eight fields the server's consent view copies", () => {
    expect([...AUTHORIZE_FIELDS].sort()).toEqual(
      [
        "client_id",
        "code_challenge",
        "code_challenge_method",
        "redirect_uri",
        "resource",
        "response_type",
        "scope",
        "state",
      ].sort(),
    );
  });
});

describe("destinationLabel", () => {
  it("is the host for a website", () => {
    expect(destinationLabel({ redirect_label: "claude.ai", on_this_computer: false })).toBe("claude.ai");
  });

  it("says so when the assistant is an app on this computer", () => {
    expect(destinationLabel({ redirect_label: "localhost:33418", on_this_computer: true })).toBe(
      "an app on this computer (localhost:33418)",
    );
  });
});

describe("connectionStatus", () => {
  const later = "2026-03-01T00:00:00Z";
  const earlier = "2026-01-01T00:00:00Z";
  const now = new Date("2026-02-01T00:00:00Z");

  it("is active until it ends", () => {
    expect(connectionStatus({ status: "active", expires_at: later }, now)).toBe("active");
  });

  it("is expired once the end has passed, even if the server's copy is a minute old", () => {
    expect(connectionStatus({ status: "active", expires_at: earlier }, now)).toBe("expired");
  });

  it("is revoked whatever the date", () => {
    expect(connectionStatus({ status: "revoked", expires_at: later }, now)).toBe("revoked");
    expect(connectionStatus({ status: "revoked", expires_at: earlier }, now)).toBe("revoked");
  });
});

describe("connectionFacts", () => {
  it("always gives the same labels in the same order", () => {
    const facts = connectionFacts({
      created_at: "2026-11-03T08:30:00+08:00",
      last_used_at: null,
      expires_at: "2027-02-01T08:30:00+08:00",
    });
    expect(facts.map((fact) => fact.label)).toEqual(["Connected", "Last used", "Ends"]);
    expect(facts[1]?.value).toBe("Never");
    expect(facts[0]?.value).toBe("3 Nov 2026");
  });
});

describe("endsOn", () => {
  it("counts calendar days from now", () => {
    expect(endsOn(90, new Date(2026, 11, 14, 12))).toBe("14 Mar 2027");
  });
});

describe("constants", () => {
  it("point at the right places", () => {
    expect(CLAUDE_CONNECTORS_URL).toBe("https://claude.ai/settings/connectors");
    expect(TUTORIAL_PATH).toBe("/settings/assistant-tutorial");
    expect(MAX_CONNECTIONS).toBe(10);
  });

  it("name the four permissions that let a role change something", () => {
    expect(CHANGING_PERMISSIONS).toEqual([
      "loans.request",
      "loans.manage",
      "storage.request",
      "storage.manage",
    ]);
  });

  it("keep the 90 days the server uses", () => {
    expect(CONNECTION_NOTE).toMatch(/90 days/);
  });
});
