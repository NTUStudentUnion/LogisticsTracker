import { describe, expect, it } from "vitest";
import { formatDateTime } from "./format";
import { loanSteps, storageSteps, type LoanFacts, type StorageFacts } from "./lifecycle";

const loan = (patch: Partial<LoanFacts>): LoanFacts => ({
  status: "requested",
  created_at: "2026-12-01T09:00:00+08:00",
  requested_by_name: "Priya",
  decided_at: null,
  decided_by_name: "",
  needed_from: "2026-12-10",
  due_date: "2026-12-19",
  date_out: null,
  issued_by_name: "",
  returned_at: null,
  is_overdue: false,
  lines: [{ outstanding: 4 }, { outstanding: 0 }],
  ...patch,
});

const states = (steps: { label: string; state: string }[]) =>
  steps.map((step) => `${step.label}: ${step.state}`);

describe("loanSteps", () => {
  it("waits at the decision while the loan is requested", () => {
    expect(states(loanSteps(loan({})))).toEqual([
      "Requested: done",
      "Decision: current",
      "Hand-over: upcoming",
      "Return: upcoming",
    ]);
  });

  it("waits to be handed over once approved, and says from when", () => {
    const steps = loanSteps(loan({ status: "approved", decided_at: "2026-12-02T10:00:00+08:00" }));
    expect(states(steps)[2]).toBe("Hand-over: current");
    expect(steps[2].lines).toEqual(["Collect from 10 Dec 2026"]);
  });

  it("marks a loan that is out past its date as late", () => {
    const steps = loanSteps(loan({ status: "on_loan", date_out: "2026-12-10", is_overdue: true }));
    expect(states(steps)[3]).toBe("Return: late");
    expect(steps[3].lines).toEqual(["Due back 19 Dec 2026", "Overdue"]);
  });

  it("says how much is still out on a partly returned loan", () => {
    const steps = loanSteps(loan({ status: "partly_returned", date_out: "2026-12-10" }));
    expect(states(steps)[3]).toBe("Return: current");
    expect(steps[3].lines).toContain("4 items still out");
  });

  it("is done at every step once returned", () => {
    const steps = loanSteps(loan({ status: "returned", returned_at: "2026-12-18T17:00:00+08:00" }));
    expect(steps.every((step) => step.state === "done")).toBe(true);
    expect(steps[3].lines).toEqual([formatDateTime("2026-12-18T17:00:00+08:00")]);
  });

  it("ends at the rejection, with who and when", () => {
    const steps = loanSteps(
      loan({ status: "rejected", decided_at: "2026-12-02T10:00:00+08:00", decided_by_name: "Jamie" }),
    );
    expect(states(steps)).toEqual(["Requested: done", "Rejected: rejected"]);
    expect(steps[1].lines).toEqual([formatDateTime("2026-12-02T10:00:00+08:00"), "by Jamie"]);
  });

  it("claims nothing about the decision of a cancelled loan", () => {
    const steps = loanSteps(
      loan({ status: "cancelled", decided_at: "2026-12-02T10:00:00+08:00", decided_by_name: "Jamie" }),
    );
    expect(states(steps)).toEqual(["Requested: done", "Cancelled: cancelled"]);
    expect(steps[1].lines).toEqual([]);
  });
});

describe("storageSteps", () => {
  const entry = (patch: Partial<StorageFacts>): StorageFacts => ({
    status: "approved",
    direction: "put_in",
    created_at: "2026-12-01T09:00:00+08:00",
    requested_by_name: "Priya",
    decided_at: "2026-12-02T10:00:00+08:00",
    decided_by_name: "Jamie",
    date: null,
    completed_at: null,
    completed_by_name: "",
    ...patch,
  });

  it("names the last step after the direction", () => {
    expect(states(storageSteps(entry({})))[2]).toBe("To be put in: current");
    expect(states(storageSteps(entry({ direction: "took_out", status: "requested" })))[2]).toBe(
      "To be taken out: upcoming",
    );
    expect(states(storageSteps(entry({ direction: "took_out", status: "completed" })))[2]).toBe(
      "Taken out: done",
    );
  });

  it("is done once the items are recorded: the day they moved, and when and by whom it was recorded", () => {
    const recorded = "2026-12-06T08:30:00+08:00";
    const steps = storageSteps(
      entry({ status: "completed", date: "2026-12-05", completed_at: recorded, completed_by_name: "Sam" }),
    );
    expect(steps[2]).toEqual({
      label: "Put in",
      state: "done",
      lines: ["5 Dec 2026", `Recorded ${formatDateTime(recorded)}`, "by Sam"],
    });
  });
});
