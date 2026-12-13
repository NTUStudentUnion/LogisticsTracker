import { describe, expect, it } from "vitest";
import {
  DEFAULT_EXPIRY_DAYS,
  DEFAULT_SCOPE,
  EXPIRY_CHOICES,
  KEY_LIST_REFRESH_MS,
  KEY_NAME_MAX_LENGTH,
  KEY_PREFIX,
  LAST_USED_NOTE,
  LAST_USED_RESOLUTION_MS,
  MAX_ACTIVE_KEYS,
  SCOPE_CHOICES,
  activeKeyCount,
  atKeyLimit,
  claudeCodeCommand,
  curlCommand,
  displayPrefix,
  expiryDate,
  jsonConfig,
  keyFacts,
  keyNameProblem,
  keyStatus,
  lastUsedLabel,
  mcpUrl,
  powerShellCommand,
  powerShellQuote,
  scopeLabel,
  shellQuote,
  statusLabel,
  warnBeforeClosing,
} from "./accessKeys";
import { formatDateTime } from "./format";

const URL = "https://tracker.example.org/api/mcp";
// A made-up key of the real shape: lt_pat_ and 43 URL-safe characters.
const KEY = `${KEY_PREFIX}${"AbCdEfGh".repeat(5)}XyZ`;

describe("the choices", () => {
  it("offers 30, 90 and 365 days, with 90 as the default", () => {
    expect(EXPIRY_CHOICES.map((choice) => choice.days)).toEqual([30, 90, 365]);
    expect(DEFAULT_EXPIRY_DAYS).toBe(90);
    expect(EXPIRY_CHOICES.map((choice) => choice.days)).toContain(DEFAULT_EXPIRY_DAYS);
  });

  it("starts on read only, the safer choice", () => {
    expect(DEFAULT_SCOPE).toBe("read");
    expect(SCOPE_CHOICES.map((choice) => choice.value)).toEqual(["read", "read_write"]);
  });

  it("names the two kinds of access in words", () => {
    expect(scopeLabel("read")).toBe("Read only");
    expect(scopeLabel("read_write")).toBe("Read and act");
  });

  it("works out the day a new key stops working, in whole calendar days", () => {
    const now = new Date(2026, 11, 12, 15, 30); // 12 Dec 2026, 03:30pm
    expect(expiryDate(30, now)).toEqual(new Date(2027, 0, 11, 15, 30));
    expect(expiryDate(90, now)).toEqual(new Date(2027, 2, 12, 15, 30));
    expect(expiryDate(365, now)).toEqual(new Date(2027, 11, 12, 15, 30));
  });

  it("does not move the date it was given", () => {
    const now = new Date(2026, 11, 12);
    expiryDate(30, now);
    expect(now).toEqual(new Date(2026, 11, 12));
  });
});

describe("keyStatus", () => {
  const now = new Date("2026-12-12T12:00:00Z");
  const live = "2027-01-01T00:00:00Z";
  const past = "2026-12-01T00:00:00Z";

  it("is active before the expiry and while nothing has revoked it", () => {
    expect(keyStatus({ expires_at: live, revoked_at: null }, now)).toBe("active");
  });

  it("is expired at and after the expiry moment", () => {
    expect(keyStatus({ expires_at: past, revoked_at: null }, now)).toBe("expired");
    expect(keyStatus({ expires_at: "2026-12-12T12:00:00Z", revoked_at: null }, now)).toBe("expired");
  });

  it("is revoked once revoked, whether or not it has also expired", () => {
    expect(keyStatus({ expires_at: live, revoked_at: "2026-12-10T00:00:00Z" }, now)).toBe("revoked");
    expect(keyStatus({ expires_at: past, revoked_at: "2026-12-02T00:00:00Z" }, now)).toBe("revoked");
  });

  it("has a plain word for each status", () => {
    expect(statusLabel("active")).toBe("Active");
    expect(statusLabel("expired")).toBe("Expired");
    expect(statusLabel("revoked")).toBe("Revoked");
  });
});

describe("the limit on keys", () => {
  const now = new Date("2026-12-12T12:00:00Z");
  const active = { expires_at: "2027-01-01T00:00:00Z", revoked_at: null };
  const expired = { expires_at: "2026-11-01T00:00:00Z", revoked_at: null };
  const revoked = { expires_at: "2027-01-01T00:00:00Z", revoked_at: "2026-12-01T00:00:00Z" };

  it("counts only the keys that still work", () => {
    expect(activeKeyCount([active, expired, revoked, active], now)).toBe(2);
    expect(activeKeyCount([], now)).toBe(0);
  });

  it("is reached at ten active keys, not before", () => {
    expect(MAX_ACTIVE_KEYS).toBe(10);
    const nine = Array.from({ length: 9 }, () => active);
    expect(atKeyLimit(nine, now)).toBe(false);
    expect(atKeyLimit([...nine, active], now)).toBe(true);
  });

  it("is not reached by old keys, however many there are", () => {
    const many = [
      ...Array.from({ length: 9 }, () => active),
      ...Array.from({ length: 5 }, () => expired),
      revoked,
    ];
    expect(atKeyLimit(many, now)).toBe(false);
  });

  it("lets a key that has just expired free a place", () => {
    const keys = Array.from({ length: 10 }, () => ({ expires_at: "2026-12-12T13:00:00Z", revoked_at: null }));
    expect(atKeyLimit(keys, new Date("2026-12-12T12:59:59Z"))).toBe(true);
    expect(atKeyLimit(keys, new Date("2026-12-12T13:00:01Z"))).toBe(false);
  });
});

describe("how often the list is refreshed", () => {
  it("asks again as often as the server can have something new, and no oftener", () => {
    expect(LAST_USED_RESOLUTION_MS).toBe(60_000); // backend/apps/accounts/services.py: LAST_USED_RESOLUTION
    expect(KEY_LIST_REFRESH_MS).toBe(LAST_USED_RESOLUTION_MS);
  });

  it("tells people the truth about it, in the same terms", () => {
    expect(LAST_USED_NOTE).toMatch(/at most once a minute/);
    expect(LAST_USED_NOTE).toMatch(/checks again about once a minute/);
    expect(LAST_USED_NOTE).not.toMatch(/live|instant|real.?time/i);
  });
});

describe("how a key is shown", () => {
  it("says Never for a key nothing has used", () => {
    expect(lastUsedLabel(null)).toBe("Never");
    expect(lastUsedLabel(undefined)).toBe("Never");
  });

  it("gives the date and time of the last use in the house style", () => {
    const used = new Date(2026, 10, 3, 8, 30).toISOString();
    expect(lastUsedLabel(used)).toBe(formatDateTime(used));
    expect(lastUsedLabel(used)).toBe("3 Nov 2026, 08:30am");
  });

  it("shows the non-secret start of the key", () => {
    expect(displayPrefix("AbCd1234")).toBe("lt_pat_AbCd1234…");
  });
});

describe("keyFacts", () => {
  const key = {
    created_at: new Date(2026, 9, 3, 9, 0).toISOString(),
    last_used_at: new Date(2026, 9, 20, 14, 5).toISOString(),
    expires_at: new Date(2027, 0, 1, 9, 0).toISOString(),
    revoked_at: null as string | null,
  };

  it("gives a key that works Created, Last used and Expires, in that order", () => {
    expect(keyFacts(key)).toEqual([
      { label: "Created", value: "3 Oct 2026" },
      { label: "Last used", value: "20 Oct 2026, 02:05pm" },
      { label: "Expires", value: "1 Jan 2027" },
    ]);
  });

  it("keeps the expiry of a revoked key and adds when it was revoked", () => {
    const revoked = { ...key, revoked_at: new Date(2026, 9, 25, 10, 0).toISOString() };
    expect(keyFacts(revoked)).toEqual([
      { label: "Created", value: "3 Oct 2026" },
      { label: "Last used", value: "20 Oct 2026, 02:05pm" },
      { label: "Expires", value: "1 Jan 2027" },
      { label: "Revoked", value: "25 Oct 2026" },
    ]);
  });

  it("says Never for a key that was never used, and still shows its expiry", () => {
    const facts = keyFacts({ ...key, last_used_at: null });
    expect(facts.find((fact) => fact.label === "Last used")?.value).toBe("Never");
    expect(facts.find((fact) => fact.label === "Expires")?.value).toBe("1 Jan 2027");
  });

  it("uses the same labels for every key, so a column never changes meaning", () => {
    const revoked = { ...key, revoked_at: new Date(2026, 9, 25).toISOString() };
    const labels = (facts: { label: string }[]) => facts.map((fact) => fact.label);
    expect(labels(keyFacts(revoked)).slice(0, 3)).toEqual(labels(keyFacts(key)));
  });
});

describe("keyNameProblem", () => {
  it("accepts an ordinary name", () => {
    expect(keyNameProblem("Laptop assistant")).toBeNull();
    expect(keyNameProblem("  Laptop assistant  ")).toBeNull();
    expect(keyNameProblem("a")).toBeNull();
  });

  it("asks for a name", () => {
    expect(keyNameProblem("")).toMatch(/name/);
    expect(keyNameProblem("   ")).toMatch(/name/);
  });

  it("allows 60 characters and refuses 61", () => {
    expect(keyNameProblem("x".repeat(KEY_NAME_MAX_LENGTH))).toBeNull();
    expect(keyNameProblem("x".repeat(KEY_NAME_MAX_LENGTH + 1))).toMatch(/60 characters/);
  });

  it("refuses a pasted key, so the secret never lands in a list or the audit log", () => {
    expect(keyNameProblem(KEY)).toMatch(/looks like the key itself/);
    expect(keyNameProblem(`my ${KEY_PREFIX}`)).toMatch(/looks like the key itself/);
  });
});

describe("mcpUrl", () => {
  it("is the site's origin plus /api/mcp", () => {
    expect(mcpUrl("https://tracker.example.org")).toBe(URL);
    expect(mcpUrl("http://localhost:5173")).toBe("http://localhost:5173/api/mcp");
  });

  it("does not double a trailing slash", () => {
    expect(mcpUrl("https://tracker.example.org/")).toBe(URL);
  });
});

describe("shellQuote", () => {
  it("leaves a plain word alone and quotes anything with a space or a symbol", () => {
    expect(shellQuote("https://tracker.example.org:8443/api/mcp")).toBe(
      "https://tracker.example.org:8443/api/mcp",
    );
    expect(shellQuote("Authorization: Bearer x")).toBe("'Authorization: Bearer x'");
    expect(shellQuote("a&b")).toBe("'a&b'");
    expect(shellQuote("$HOME")).toBe("'$HOME'");
  });

  it("closes and reopens the quotes around a single quote", () => {
    expect(shellQuote("it's")).toBe(`'it'\\''s'`);
  });
});

describe("the Claude Code command", () => {
  it("adds the server over HTTP with the key in a header", () => {
    expect(claudeCodeCommand(URL, KEY)).toBe(
      `claude mcp add --transport http logistics-tracker ${URL} --header 'Authorization: Bearer ${KEY}'`,
    );
  });

  it("keeps the key out of the address", () => {
    expect(claudeCodeCommand(URL, KEY).split(" ")).not.toContain(`${URL}?token=${KEY}`);
    expect(claudeCodeCommand(URL, KEY)).not.toContain("?");
  });
});

describe("the JSON configuration", () => {
  it("is valid JSON with the url and the header", () => {
    const config = JSON.parse(jsonConfig(URL, KEY));
    expect(config).toEqual({
      mcpServers: {
        "logistics-tracker": { type: "http", url: URL, headers: { Authorization: `Bearer ${KEY}` } },
      },
    });
  });

  it("is indented for reading", () => {
    expect(jsonConfig(URL, KEY)).toContain('\n  "mcpServers": {\n    "logistics-tracker": {');
  });
});

describe("the curl command", () => {
  const command = curlCommand(URL, KEY);

  it("posts to the endpoint with the key as a bearer header and a JSON body", () => {
    expect(command.startsWith(`curl -s ${URL} `)).toBe(true);
    expect(command).toContain(`-H 'Authorization: Bearer ${KEY}'`);
    expect(command).toContain("-H 'Content-Type: application/json'");
    expect(command).toContain("-d '");
  });

  it("sends a body that is one JSON-RPC call to whoami", () => {
    const body = /-d '(.*)'$/.exec(command)?.[1] ?? "";
    expect(JSON.parse(body)).toEqual({
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name: "whoami", arguments: {} },
    });
  });

  it("puts the key nowhere but the header", () => {
    expect(command.split(KEY)).toHaveLength(2);
  });
});

describe("the PowerShell command", () => {
  const command = powerShellCommand(URL, KEY);

  it("does not use curl, which in Windows PowerShell is another command with other options", () => {
    expect(command.startsWith("Invoke-RestMethod -Method Post ")).toBe(true);
    expect(command).not.toMatch(/\bcurl\b/);
  });

  it("posts to the endpoint with the key as a bearer header and a JSON body", () => {
    expect(command).toContain(`-Uri '${URL}'`);
    expect(command).toContain(`-Headers @{ Authorization = 'Bearer ${KEY}' }`);
    expect(command).toContain("-ContentType 'application/json'");
  });

  it("sends the same whoami call as the curl line, kept in single quotes so its own quotes survive", () => {
    const body = /-Body '(.*)' \| /.exec(command)?.[1] ?? "";
    expect(JSON.parse(body)).toEqual({
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name: "whoami", arguments: {} },
    });
    const curlBody = /-d '(.*)'$/.exec(curlCommand(URL, KEY))?.[1];
    expect(body).toBe(curlBody);
  });

  it("shows the answer as readable JSON, and puts the key nowhere but the header", () => {
    expect(command.endsWith("| ConvertTo-Json -Depth 8")).toBe(true);
    expect(command.split(KEY)).toHaveLength(2);
  });
});

describe("powerShellQuote", () => {
  it("wraps a value in single quotes, where nothing is expanded", () => {
    expect(powerShellQuote("$env:USERNAME")).toBe("'$env:USERNAME'");
    expect(powerShellQuote("a b")).toBe("'a b'");
  });

  it("doubles a single quote", () => {
    expect(powerShellQuote("it's")).toBe("'it''s'");
  });
});

describe("warnBeforeClosing", () => {
  it("asks first when a key is on show and has not been copied", () => {
    expect(warnBeforeClosing({ keyShown: true, copied: false })).toBe(true);
  });

  it("does not ask once the key has been copied", () => {
    expect(warnBeforeClosing({ keyShown: true, copied: true })).toBe(false);
  });

  it("does not ask while the form is still being filled in", () => {
    expect(warnBeforeClosing({ keyShown: false, copied: false })).toBe(false);
  });
});

describe("what the access choices say about the data", () => {
  it("tells a read only key's owner that what is looked up goes to the AI service", () => {
    const read = SCOPE_CHOICES.find((choice) => choice.value === "read");
    expect(read?.description).toMatch(/sent to the AI service/);
    expect(read?.description).toMatch(/cannot change anything/);
  });
});
