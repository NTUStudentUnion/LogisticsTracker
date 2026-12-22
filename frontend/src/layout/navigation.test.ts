import { describe, expect, it } from "vitest";
import { ADMIN_NAV, MAIN_NAV, visibleNav } from "./navigation";

const holding =
  (...held: string[]) =>
  (...codes: string[]) =>
    codes.some((code) => held.includes(code));

describe("visibleNav", () => {
  it("gives a committee member the sections they may use, and no administration", () => {
    const member = holding("inventory.view", "loans.view", "storage.view");
    expect(visibleNav(MAIN_NAV, member).map((item) => item.to)).toEqual([
      "/",
      "/inventory",
      "/loans",
      "/storage",
    ]);
    expect(visibleNav(ADMIN_NAV, member)).toEqual([]);
  });

  it("shows only the dashboard to a role with no permissions", () => {
    expect(visibleNav(MAIN_NAV, holding()).map((item) => item.to)).toEqual(["/"]);
  });

  it("shows an administration page to the person who may manage it", () => {
    expect(visibleNav(ADMIN_NAV, holding("audit.view")).map((item) => item.to)).toEqual(["/admin/audit"]);
  });
});
