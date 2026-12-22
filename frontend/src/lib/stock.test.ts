import { describe, expect, it } from "vitest";
import { stockParts } from "./stock";

describe("stockParts", () => {
  it("divides what is owned into four parts, in the order they are drawn", () => {
    const parts = stockParts({ available: 19, reserved: 4, on_loan: 5, damaged_qty: 2 });
    expect(parts.map((part) => [part.key, part.value])).toEqual([
      ["available", 19],
      ["reserved", 4],
      ["out", 5],
      ["damaged", 2],
    ]);
  });

  it("never gives a part a negative length", () => {
    expect(stockParts({ available: -3, reserved: 8, on_loan: 0 })[0].value).toBe(0);
  });

  it("counts no damage where none is recorded", () => {
    expect(stockParts({ available: 1, reserved: 0, on_loan: 0 })[3].value).toBe(0);
  });
});
