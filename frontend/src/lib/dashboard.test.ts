import { describe, expect, it } from "vitest";
import type { Dashboard } from "@/api/types";
import { attentionList, dashboardSummary, moreToSee } from "./dashboard";

type Loans = NonNullable<Dashboard["loans"]>;
type Storage = NonNullable<Dashboard["storage"]>;

const loans = (patch: Partial<Loans> = {}): Loans => ({
  waiting: 0,
  to_hand_over: 0,
  out: 0,
  overdue: 0,
  due_soon: 0,
  overdue_list: [],
  waiting_list: [],
  ...patch,
});

const storage = (patch: Partial<Storage> = {}): Storage => ({
  waiting: 0,
  stored_items: 0,
  stored_qty: 0,
  past_removal: 0,
  waiting_list: [],
  ...patch,
});

const dashboard = (patch: Partial<Dashboard> = {}): Dashboard => ({
  loans: loans(),
  storage: storage(),
  inventory: null,
  ...patch,
});

describe("dashboardSummary", () => {
  it("says so when nothing is waiting", () => {
    expect(dashboardSummary(dashboard())).toBe("Nothing is overdue or waiting for a decision.");
  });

  it("counts loan and storage requests together", () => {
    expect(
      dashboardSummary(dashboard({ loans: loans({ waiting: 1 }), storage: storage({ waiting: 2 }) })),
    ).toBe("3 requests are waiting for a decision.");
  });

  it("joins the two into one sentence, in the singular where there is one", () => {
    expect(dashboardSummary(dashboard({ loans: loans({ overdue: 1, waiting: 1, to_hand_over: 2 }) }))).toBe(
      "1 loan is overdue and 1 request is waiting for a decision.",
    );
  });

  it("says nothing to a person who sees neither loans nor storage", () => {
    expect(dashboardSummary(dashboard({ loans: null, storage: null }))).toBe("");
  });
});

describe("attentionList", () => {
  it("leaves low stock to its own panel", () => {
    const list = attentionList(
      dashboard({
        loans: loans({ to_hand_over: 1 }),
        inventory: {
          item_count: 1,
          low_stock_count: 1,
          low_stock: [{ id: 3, name: "Megaphone", location_name: "SU Room", in_room: 1 }],
        },
      }),
    );
    expect(list.map((entry) => entry.to)).toEqual(["/loans?view=approved"]);
  });
});

describe("moreToSee", () => {
  it("links to the rest of a list the server cut short", () => {
    expect(moreToSee(dashboard({ loans: loans({ waiting: 8 }) }))).toEqual([
      { to: "/loans?view=requested", label: "All 8 loan requests" },
    ]);
  });

  it("offers nothing when every row was sent", () => {
    expect(moreToSee(dashboard())).toEqual([]);
  });
});
