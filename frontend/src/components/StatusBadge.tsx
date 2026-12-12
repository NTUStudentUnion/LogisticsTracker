import type { LoanStatus, StorageStatus } from "@/api/types";
import { Badge, type Tone } from "./ui";

// Each status has a fixed tone. The tones stay distinct from one another in both themes (index.css), and
// the label always says the status in words, so colour is never the only cue.

export const LOAN_STATUS: Record<LoanStatus, { label: string; tone: Tone }> = {
  requested: { label: "Waiting for decision", tone: "yellow" },
  approved: { label: "Approved", tone: "sky" },
  rejected: { label: "Rejected", tone: "red" },
  cancelled: { label: "Cancelled", tone: "neutral" },
  on_loan: { label: "On loan", tone: "blue" },
  partly_returned: { label: "Partly returned", tone: "blue" },
  returned: { label: "Returned", tone: "teal" },
};

export const STORAGE_STATUS: Record<StorageStatus, { label: string; tone: Tone }> = {
  requested: { label: "Waiting for decision", tone: "yellow" },
  approved: { label: "Approved", tone: "sky" },
  completed: { label: "Completed", tone: "teal" },
  rejected: { label: "Rejected", tone: "red" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export function LoanStatusBadge({ status, overdue }: { status: LoanStatus; overdue?: boolean }) {
  const { label, tone } = LOAN_STATUS[status];
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Badge tone={tone}>{label}</Badge>
      {overdue && <Badge tone="coral">Overdue</Badge>}
    </span>
  );
}

export function StorageStatusBadge({ status }: { status: StorageStatus }) {
  const { label, tone } = STORAGE_STATUS[status];
  return <Badge tone={tone}>{label}</Badge>;
}

export function DirectionBadge({ direction }: { direction: "put_in" | "took_out" }) {
  return (
    <Badge tone={direction === "put_in" ? "sky" : "yellow"}>
      {direction === "put_in" ? "Put in" : "Take out"}
    </Badge>
  );
}
