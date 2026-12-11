import { describe, expect, it } from "vitest";
import { addDays, dueLabel, formatDate, formatDateTime, formatTime, plural, toISODate } from "./format";

describe("formatDate", () => {
  it("uses the house style, without a leading zero on the day", () => {
    expect(formatDate("2020-11-03")).toBe("3 Nov 2020");
    expect(formatDate("2026-01-30")).toBe("30 Jan 2026");
  });

  it("reads a date-only string as a local date, not UTC", () => {
    const date = new Date(2026, 11, 31);
    expect(formatDate(toISODate(date))).toBe("31 Dec 2026");
  });

  it("shows an en dash for empty or invalid values", () => {
    expect(formatDate(null)).toBe("–");
    expect(formatDate(undefined)).toBe("–");
    expect(formatDate("not a date")).toBe("–");
  });
});

describe("formatTime", () => {
  it("uses lower-case am/pm with a leading zero", () => {
    expect(formatTime(new Date(2020, 10, 3, 8, 30))).toBe("08:30am");
    expect(formatTime(new Date(2020, 10, 3, 17, 40))).toBe("05:40pm");
  });

  it("handles midnight and noon", () => {
    expect(formatTime(new Date(2020, 10, 3, 0, 5))).toBe("12:05am");
    expect(formatTime(new Date(2020, 10, 3, 12, 0))).toBe("12:00pm");
  });
});

describe("formatDateTime", () => {
  it("joins date and time", () => {
    expect(formatDateTime(new Date(2020, 10, 3, 8, 30))).toBe("3 Nov 2020, 08:30am");
  });
});

describe("addDays", () => {
  it("crosses month and year boundaries", () => {
    expect(addDays("2026-12-30", 3)).toBe("2027-01-02");
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
  });
});

describe("plural", () => {
  it("chooses the singular for exactly one", () => {
    expect(plural(1, "item")).toBe("1 item");
    expect(plural(0, "item")).toBe("0 items");
    expect(plural(2, "entry", "entries")).toBe("2 entries");
  });
});

describe("dueLabel", () => {
  const today = "2026-12-12";
  it("describes how far away the due date is", () => {
    expect(dueLabel("2026-12-09", today)).toBe("overdue by 3 days");
    expect(dueLabel("2026-12-11", today)).toBe("overdue by 1 day");
    expect(dueLabel("2026-12-12", today)).toBe("due today");
    expect(dueLabel("2026-12-13", today)).toBe("due tomorrow");
    expect(dueLabel("2026-12-20", today)).toBe("due in 8 days");
  });
});
