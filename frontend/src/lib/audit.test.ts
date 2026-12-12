import { describe, expect, it } from "vitest";
import { parseVia } from "./audit";

describe("parseVia", () => {
  it("is null when the person acted directly", () => {
    expect(parseVia("")).toBeNull();
    expect(parseVia("   ")).toBeNull();
    expect(parseVia(null)).toBeNull();
    expect(parseVia(undefined)).toBeNull();
  });

  it("splits the channel from the key's name", () => {
    expect(parseVia("MCP: Laptop assistant")).toEqual({ channel: "MCP", name: "Laptop assistant" });
  });

  it("keeps the key's prefix, which tells two keys with one name apart", () => {
    expect(parseVia("MCP: Laptop assistant (AbCd1234)")).toEqual({
      channel: "MCP",
      name: "Laptop assistant (AbCd1234)",
    });
  });

  it("keeps a colon inside the key's name", () => {
    expect(parseVia("MCP: Claude: work laptop")).toEqual({ channel: "MCP", name: "Claude: work laptop" });
  });

  it("copes with no name or no space after the colon", () => {
    expect(parseVia("MCP:")).toEqual({ channel: "MCP", name: "" });
    expect(parseVia("MCP:Laptop")).toEqual({ channel: "MCP", name: "Laptop" });
  });

  it("keeps a label with no colon whole, so a new way of acting still shows", () => {
    expect(parseVia("Import")).toEqual({ channel: "Import", name: "" });
  });
});
