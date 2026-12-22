/**
 * Where a loan or a storage request has got to, as the steps of its life: asked for, decided, and carried out
 * (and, for a loan, returned). The detail pages draw them as a rail (`components/Lifecycle.tsx`). Pure, so it
 * is tested in Node.
 *
 * A step that has happened is named for what happened ("Returned"); one that has not is named for what is to
 * come ("Return"), so the rail never reads as if it had.
 *
 * Only what the server records is said. A cancelled record says nothing about an approval or when it was
 * cancelled: a requester's cancellation keeps the earlier decision's time, and a manager's replaces it.
 */
import type { Loan, StorageEntry } from "@/api/types";
import { formatDate, formatDateTime, plural } from "./format";

export type StepState = "done" | "current" | "late" | "upcoming" | "rejected" | "cancelled";

export interface Step {
  label: string;
  state: StepState;
  /** A few short facts under the label: a date, who did it, what it is waiting for. */
  lines: string[];
}

const facts = (...values: (string | false | null | undefined)[]) =>
  values.filter((value): value is string => Boolean(value));
/** A day something happened on. */
const on = (value: string | null | undefined) => (value ? formatDate(value) : null);
/** A moment the server stamped, with its time of day. */
const at = (value: string | null | undefined) => (value ? formatDateTime(value) : null);
const by = (name: string | null | undefined) => (name ? `by ${name}` : null);

export type LoanFacts = Pick<
  Loan,
  | "status"
  | "created_at"
  | "requested_by_name"
  | "decided_at"
  | "decided_by_name"
  | "needed_from"
  | "due_date"
  | "date_out"
  | "issued_by_name"
  | "returned_at"
  | "is_overdue"
> & { lines: { outstanding: number }[] };

export function loanSteps(loan: LoanFacts): Step[] {
  const requested: Step = {
    label: "Requested",
    state: "done",
    lines: facts(at(loan.created_at), by(loan.requested_by_name)),
  };
  if (loan.status === "rejected") {
    return [
      requested,
      { label: "Rejected", state: "rejected", lines: facts(at(loan.decided_at), by(loan.decided_by_name)) },
    ];
  }
  if (loan.status === "cancelled") {
    return [requested, { label: "Cancelled", state: "cancelled", lines: [] }];
  }

  const out = loan.status === "on_loan" || loan.status === "partly_returned";
  const returned = loan.status === "returned";
  const stillOut = loan.lines.reduce((total, line) => total + line.outstanding, 0);

  const approval: Step =
    loan.status === "requested"
      ? { label: "Decision", state: "current", lines: ["Waiting for approval"] }
      : { label: "Approved", state: "done", lines: facts(at(loan.decided_at), by(loan.decided_by_name)) };
  const handover: Step =
    out || returned
      ? { label: "Handed over", state: "done", lines: facts(on(loan.date_out), by(loan.issued_by_name)) }
      : {
          label: "Hand-over",
          state: loan.status === "approved" ? "current" : "upcoming",
          lines: facts(`Collect from ${formatDate(loan.needed_from)}`),
        };
  const back: Step = returned
    ? { label: "Returned", state: "done", lines: facts(at(loan.returned_at)) }
    : {
        label: "Return",
        state: out ? (loan.is_overdue ? "late" : "current") : "upcoming",
        lines: facts(
          `Due back ${formatDate(loan.due_date)}`,
          loan.is_overdue && "Overdue",
          loan.status === "partly_returned" && `${plural(stillOut, "item")} still out`,
        ),
      };
  return [requested, approval, handover, back];
}

export type StorageFacts = Pick<
  StorageEntry,
  | "status"
  | "direction"
  | "created_at"
  | "requested_by_name"
  | "decided_at"
  | "decided_by_name"
  | "date"
  | "completed_at"
  | "completed_by_name"
>;

export function storageSteps(entry: StorageFacts): Step[] {
  const requested: Step = {
    label: "Requested",
    state: "done",
    lines: facts(at(entry.created_at), by(entry.requested_by_name)),
  };
  if (entry.status === "rejected") {
    return [
      requested,
      { label: "Rejected", state: "rejected", lines: facts(at(entry.decided_at), by(entry.decided_by_name)) },
    ];
  }
  if (entry.status === "cancelled") {
    return [requested, { label: "Cancelled", state: "cancelled", lines: [] }];
  }

  const putIn = entry.direction === "put_in";
  const approval: Step =
    entry.status === "requested"
      ? { label: "Decision", state: "current", lines: ["Waiting for approval"] }
      : { label: "Approved", state: "done", lines: facts(at(entry.decided_at), by(entry.decided_by_name)) };
  const carriedOut: Step =
    entry.status === "completed"
      ? {
          label: putIn ? "Put in" : "Taken out",
          state: "done",
          lines: facts(
            on(entry.date),
            entry.completed_at && `Recorded ${formatDateTime(entry.completed_at)}`,
            by(entry.completed_by_name),
          ),
        }
      : {
          label: putIn ? "To be put in" : "To be taken out",
          state: entry.status === "approved" ? "current" : "upcoming",
          lines: entry.status === "approved" ? ["Waiting to be recorded"] : [],
        };
  return [requested, approval, carriedOut];
}
