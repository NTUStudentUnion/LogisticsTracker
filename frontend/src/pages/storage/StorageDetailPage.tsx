import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import { DirectionBadge, StorageStatusBadge } from "@/components/StatusBadge";
import { Button, Card, Detail, PageHeader, QueryGate } from "@/components/ui";
import { formatDate, formatDateTime } from "@/lib/format";
import { ApproveDialog, CancelDialog, CompleteDialog, EditDialog, RejectDialog } from "./StorageDialogs";

type DialogName = "approve" | "reject" | "cancel" | "complete" | "edit";

export function StorageDetailPage() {
  const params = useParams();
  const entryId = Number(params.id);
  const { can } = useAuth();
  const [dialog, setDialog] = useState<DialogName | null>(null);
  const close = () => setDialog(null);
  const manager = can("storage.manage");

  const query = useQuery({
    queryKey: ["storage-entry", entryId],
    queryFn: () => call(api.GET("/api/v1/storage/entries/{id}/", { params: { path: { id: entryId } } })),
    enabled: Number.isFinite(entryId),
  });
  const entry = query.data;

  return (
    <>
      <p className="mb-2">
        <Link to="/storage" className="text-[13px] font-medium text-primary-blue hover:underline">
          ← Storage
        </Link>
      </p>
      <QueryGate query={query}>
        {entry && (
          <>
            <PageHeader
              title={entry.reference}
              subtitle={
                <span className="inline-flex flex-wrap items-center gap-2">
                  {entry.committee_name}
                  <DirectionBadge direction={entry.direction} />
                  <StorageStatusBadge status={entry.status} />
                </span>
              }
              actions={
                <>
                  {entry.actions.approve && <Button onClick={() => setDialog("approve")}>Approve</Button>}
                  {entry.actions.complete && (
                    <Button
                      variant={entry.actions.approve ? "secondary" : "primary"}
                      onClick={() => setDialog("complete")}
                    >
                      {entry.direction === "put_in" ? "Record put-in" : "Record take-out"}
                    </Button>
                  )}
                  {entry.actions.reject && (
                    <Button variant="secondary" onClick={() => setDialog("reject")}>
                      Reject
                    </Button>
                  )}
                  {entry.actions.edit && (
                    <Button variant="secondary" onClick={() => setDialog("edit")}>
                      Edit
                    </Button>
                  )}
                  {entry.actions.cancel && (
                    <Button variant="ghost" onClick={() => setDialog("cancel")}>
                      Cancel request
                    </Button>
                  )}
                </>
              }
            />

            {entry.status === "requested" && !manager && (
              <div className="mb-4 rounded-lg border border-line bg-yellow-100 px-4 py-3 text-yellow-800">
                Your request is waiting for the Operations Support Committee. You will get an email as soon as
                it is decided.
              </div>
            )}
            {entry.status === "completed" && entry.days_past_removal > 0 && (
              <div
                role="alert"
                className="mb-4 rounded-lg border border-secondary-coral bg-[#fde3de] px-4 py-3 text-[#7a2112]"
              >
                These items are <strong>{entry.days_past_removal} days past</strong> their expected removal
                date ({formatDate(entry.remove_by)}).
              </div>
            )}
            {(entry.status === "rejected" || entry.status === "cancelled") && entry.decision_note && (
              <Card className="mb-4 border-red-100 bg-red-50">
                <p className="text-xs font-semibold tracking-wide text-primary-red uppercase">
                  {entry.status === "rejected" ? "Reason for rejection" : "Note"}
                </p>
                <p className="mt-1 whitespace-pre-line">{entry.decision_note}</p>
              </Card>
            )}

            <Card className="max-w-3xl">
              <dl className="grid gap-5 sm:grid-cols-2">
                <Detail label="Item">
                  {entry.name} × {entry.qty}
                </Detail>
                <Detail label="Location">{entry.location_name}</Detail>
                <Detail label="Contact">
                  {entry.contact_name}
                  {entry.contact_email && (
                    <a
                      href={`mailto:${entry.contact_email}`}
                      className="block text-primary-blue hover:underline"
                    >
                      {entry.contact_email}
                    </a>
                  )}
                </Detail>
                <Detail label="Expected removal">
                  {entry.remove_by ? formatDate(entry.remove_by) : null}
                </Detail>
                <Detail label={entry.direction === "put_in" ? "Put in on" : "Taken out on"}>
                  {entry.date ? formatDate(entry.date) : null}
                </Detail>
                <Detail label="Remarks">{entry.remarks}</Detail>
                {entry.status !== "rejected" && entry.status !== "cancelled" && (
                  <Detail label="Note from the Operations Support Committee">{entry.decision_note}</Detail>
                )}
                <Detail label="Requested">
                  {formatDateTime(entry.created_at)}
                  {entry.requested_by_name && (
                    <span className="block text-[13px] text-ink-500">by {entry.requested_by_name}</span>
                  )}
                </Detail>
                <Detail label="Decided">
                  {entry.decided_at ? formatDateTime(entry.decided_at) : null}
                  {entry.decided_by_name && (
                    <span className="block text-[13px] text-ink-500">by {entry.decided_by_name}</span>
                  )}
                </Detail>
                <Detail label="Recorded">
                  {entry.completed_at ? formatDateTime(entry.completed_at) : null}
                  {entry.completed_by_name && (
                    <span className="block text-[13px] text-ink-500">by {entry.completed_by_name}</span>
                  )}
                </Detail>
              </dl>
            </Card>

            {dialog === "approve" && <ApproveDialog entry={entry} open onClose={close} />}
            {dialog === "reject" && <RejectDialog entry={entry} open onClose={close} />}
            {dialog === "cancel" && <CancelDialog entry={entry} open onClose={close} byManager={manager} />}
            {dialog === "complete" && <CompleteDialog entry={entry} open onClose={close} />}
            {dialog === "edit" && <EditDialog entry={entry} open onClose={close} />}
          </>
        )}
      </QueryGate>
    </>
  );
}
