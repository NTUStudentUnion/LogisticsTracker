import { describe, expect, it } from "vitest";
import { applyParams } from "./urlState";

const defaults = { status: "open", q: "" };

describe("applyParams", () => {
  it("sets a value", () => {
    const next = applyParams(new URLSearchParams(), { status: "returned" }, defaults);
    expect(next.toString()).toBe("status=returned");
  });

  it("removes a value that equals its default, so the default view has a clean URL", () => {
    const next = applyParams(new URLSearchParams("status=returned"), { status: "open" }, defaults);
    expect(next.toString()).toBe("");
  });

  it("removes empty values", () => {
    const next = applyParams(new URLSearchParams("q=chair"), { q: "" }, defaults);
    expect(next.has("q")).toBe(false);
  });

  it("resets the page when a filter changes", () => {
    const next = applyParams(new URLSearchParams("q=chair&page=3"), { q: "table" }, defaults);
    expect(next.get("q")).toBe("table");
    expect(next.has("page")).toBe(false);
  });

  it("keeps the page when it is the thing being changed", () => {
    const next = applyParams(new URLSearchParams("q=chair"), { page: "2" }, defaults);
    expect(next.toString()).toBe("q=chair&page=2");
  });

  it("keeps the page when a filter is set to the value it already had", () => {
    const next = applyParams(new URLSearchParams("q=chair&page=3"), { q: "chair" }, defaults);
    expect(next.get("page")).toBe("3");
  });

  it("does not mutate the input", () => {
    const current = new URLSearchParams("q=chair");
    applyParams(current, { q: "table" }, defaults);
    expect(current.toString()).toBe("q=chair");
  });
});
