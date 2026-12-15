import { describe, expect, it } from "vitest";
import type { Dashboard } from "@/api/types";
import {
  badgeText,
  bellLabel,
  buildNotifications,
  readSeen,
  seenKey,
  serialiseSeen,
  unseenCount,
} from "./notifications";

const DASHBOARD: Dashboard = {
  loans: {
    waiting: 1,
    to_hand_over: 2,
    out: 3,
    overdue: 1,
    due_soon: 0,
    overdue_list: [
      {
        id: 7,
        reference: "LN-0007",
        committee_name: "OSC",
        status: "on_loan",
        due_date: "2026-12-12",
        days_overdue: 3,
      },
    ],
    waiting_list: [
      {
        id: 9,
        reference: "LN-0009",
        committee_name: "Welfare",
        status: "requested",
        due_date: "2026-12-22",
        days_overdue: 0,
      },
    ],
  },
  storage: {
    waiting: 1,
    stored_items: 4,
    stored_qty: 20,
    past_removal: 1,
    waiting_list: [
      {
        id: 3,
        reference: "ST-0003",
        committee_name: "Culture",
        direction: "put_in",
        name: "Banners",
        qty: 5,
      },
    ],
  },
  inventory: {
    item_count: 8,
    low_stock_count: 1,
    low_stock: [{ id: 2, name: "Projector", location_name: "SU Store Room", in_room: 1 }],
  },
};

describe("the notifications", () => {
  it("lists what needs attention, most urgent first, each linking to its page", () => {
    const list = buildNotifications(DASHBOARD);
    expect(list.map((n) => [n.id, n.tone, n.to])).toEqual([
      ["loan-overdue:7", "alert", "/loans/7"],
      ["storage-past-removal:1", "warning", "/storage?tab=stored"],
      ["loan-waiting:9", "info", "/loans/9"],
      ["storage-waiting:3", "info", "/storage/requests/3"],
      ["loans-to-hand-over:2", "info", "/loans?view=approved"],
      ["low-stock:2:1", "warning", "/inventory/2"],
    ]);
  });

  it("says what each one is in plain words", () => {
    const [overdue, pastRemoval, , storage, handOver, lowStock] = buildNotifications(DASHBOARD);
    expect(overdue.title).toBe("LN-0007 is 3 days late");
    expect(overdue.detail).toBe("OSC · was due back 12 Dec 2026");
    expect(pastRemoval.title).toBe("1 stored item past the removal date");
    expect(storage.detail).toBe("Culture · Put in 5 × Banners");
    expect(handOver.title).toBe("2 approved loans to hand over");
    expect(lowStock.detail).toBe("1 usable · SU Store Room");
  });

  it("has nothing for a role that sees no part of the dashboard, or before it has loaded", () => {
    expect(buildNotifications(undefined)).toEqual([]);
    expect(buildNotifications({ loans: null, storage: null, inventory: null })).toEqual([]);
  });

  it("leaves out counts of zero", () => {
    const quiet = buildNotifications({
      ...DASHBOARD,
      loans: { ...DASHBOARD.loans!, to_hand_over: 0, overdue_list: [], waiting_list: [] },
      storage: { ...DASHBOARD.storage!, past_removal: 0, waiting_list: [] },
      inventory: null,
    });
    expect(quiet).toEqual([]);
  });
});

describe("what is new", () => {
  it("counts what was not shown when the panel was last opened", () => {
    const list = buildNotifications(DASHBOARD);
    expect(unseenCount(list, new Set())).toBe(6);
    const seen = readSeen(serialiseSeen(list));
    expect(unseenCount(list, seen)).toBe(0);
  });

  it("counts a notification as new again when what it says changes", () => {
    const seen = readSeen(serialiseSeen(buildNotifications(DASHBOARD)));
    const worse = buildNotifications({ ...DASHBOARD, storage: { ...DASHBOARD.storage!, past_removal: 2 } });
    expect(unseenCount(worse, seen)).toBe(1);
  });

  it("treats anything unreadable in storage as nothing seen", () => {
    expect(readSeen(null).size).toBe(0);
    expect(readSeen("not json").size).toBe(0);
    expect(readSeen('{"a":1}').size).toBe(0);
    expect([...readSeen('["a", 2, "b"]')]).toEqual(["a", "b"]);
  });

  it("keeps each person's seen list apart", () => {
    expect(seenKey(1)).not.toBe(seenKey(2));
  });
});

describe("the bell", () => {
  it("shows a small number, capped at 9+", () => {
    expect(badgeText(0)).toBe("");
    expect(badgeText(3)).toBe("3");
    expect(badgeText(12)).toBe("9+");
  });

  it("says the count in its name, for people who cannot see the badge", () => {
    expect(bellLabel(0)).toBe("Notifications");
    expect(bellLabel(4)).toBe("Notifications, 4 new");
  });
});
