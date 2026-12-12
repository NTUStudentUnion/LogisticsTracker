import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import { LoanStatusBadge } from "@/components/StatusBadge";
import { Button, Card, Detail, EmptyState, PageHeader, QueryGate, Table, Td, Th } from "@/components/ui";
import { dueLabel, formatDate, formatDateTime } from "@/lib/format";
import {
  ApproveDialog,
  CancelDialog,
  EditDialog,
  IssueDialog,
  RejectDialog,
  ReturnDialog,
} from "./LoanDialogs";

type DialogName = "approve" | "reject" | "cancel" | "issue" | "return" | "edit";

export function LoanDetailPage() {
  const params = useParams();
  const loanId = Number(params.id);
  const { can } = useAuth();
  const [dialog, setDialog] = useState<DialogName | null>(null);
  const close = () => setDialog(null);

  const query = useQuery({
    queryKey: ["loan", loanId],
    queryFn: () => call(api.GET("/api/v1/loans/{id}/", { params: { path: { id: loanId } } })),
    enabled: Number.isFinite(loanId),
  });
  const loan = query.data;
  const manager = can("loans.manage");

  return (
    <>
      <p className="mb-2">
        <Link to="/loans" className="text-[13px] font-medium text-primary-blue hover:underline">
          ← All loans
        </Link>
      </p>
      <QueryGate query={query}>
        {loan && (
          <>
            <PageHeader
              title={loan.reference}
              subtitle={
                <span className="inline-flex flex-wrap items-center gap-2">
                  {loan.committee_name}
                  <LoanStatusBadge status={loan.status} overdue={loan.is_overdue} />
                </span>
              }
              actions={
                <>
                  {loan.actions.approve && <Button onClick={() => setDialog("approve")}>Approve</Button>}
                  {loan.actions.issue && (
                    <Button
                      variant={loan.actions.approve ? "secondary" : "primary"}
                      onClick={() => setDialog("issue")}
                    >
                      Hand over
                    </Button>
                  )}
                  {loan.actions.record_return && (
                    <Button onClick={() => setDialog("return")}>Record return</Button>
                  )}
                  {loan.actions.reject && (
                    <Button variant="secondary" onClick={() => setDialog("reject")}>
                      Reject
                    </Button>
                  )}
                  {loan.actions.edit && (
                    <Button variant="secondary" onClick={() => setDialog("edit")}>
                      Edit
                    </Button>
                  )}
                  {loan.actions.cancel && (
                    <Button variant="ghost" onClick={() => setDialog("cancel")}>
                      Cancel loan
                    </Button>
                  )}
                </>
              }
            />

            {loan.is_overdue && (
              <div
                role="alert"
                className="mb-4 rounded-lg border border-secondary-coral bg-[#fde3de] px-4 py-3 text-[#7a2112]"
              >
                This loan is <strong>{dueLabel(loan.due_date)}</strong>. It was due back on{" "}
                {formatDate(loan.due_date)}.
              </div>
            )}
            {loan.status === "requested" && !manager && (
              <div className="mb-4 rounded-lg border border-line bg-yellow-100 px-4 py-3 text-yellow-800">
                Your request is waiting for the Operations Support Committee. You will get an email as soon as
                it is decided.
              </div>
            )}
            {(loan.status === "rejected" || loan.status === "cancelled") && loan.decision_note && (
              <Card className="mb-4 border-red-100 bg-red-50">
                <p className="text-xs font-semibold tracking-wide text-primary-red uppercase">
                  {loan.status === "rejected" ? "Reason for rejection" : "Note"}
                </p>
                <p className="mt-1 whitespace-pre-line">{loan.decision_note}</p>
              </Card>
            )}

            <div className="grid gap-6 lg:grid-cols-3">
              <div className="space-y-6 lg:col-span-2">
                <Card padded={false}>
                  <h2 className="section-title border-b border-line px-5 py-3">Items</h2>
                  <Table>
                    <thead>
                      <tr>
                        <Th>Item</Th>
                        <Th>Location</Th>
                        <Th align="right">Qty</Th>
                        <Th align="right">Returned</Th>
                        <Th align="right">Still out</Th>
                      </tr>
                    </thead>
                    <tbody>
                      {loan.lines.map((line) => (
                        <tr key={line.id}>
                          <Td className="font-medium">{line.item_name}</Td>
                          <Td>{line.location_name}</Td>
                          <Td align="right">{line.qty}</Td>
                          <Td align="right">{line.returned_qty}</Td>
                          <Td align="right">
                            {loan.status === "on_loan" || loan.status === "partly_returned"
                              ? line.outstanding
                              : "–"}
                          </Td>
                        </tr>
                      ))}
                    </tbody>
                  </Table>
                </Card>

                <Card padded={false}>
                  <h2 className="section-title border-b border-line px-5 py-3">Returns</h2>
                  {loan.returns.length === 0 ? (
                    <EmptyState title="Nothing returned yet" />
                  ) : (
                    <Table>
                      <thead>
                        <tr>
                          <Th>Date</Th>
                          <Th>Item</Th>
                          <Th align="right">Qty</Th>
                          <Th>Condition</Th>
                          <Th>Remarks</Th>
                        </tr>
                      </thead>
                      <tbody>
                        {loan.returns.map((record) => (
                          <tr key={record.id}>
                            <Td className="whitespace-nowrap">{formatDate(record.date)}</Td>
                            <Td>{record.item_name}</Td>
                            <Td align="right">{record.qty}</Td>
                            <Td>{record.condition_name}</Td>
                            <Td>
                              {record.remarks}
                              {record.recorded_by_name && (
                                <span className="block text-xs text-ink-500">
                                  by {record.recorded_by_name}
                                </span>
                              )}
                            </Td>
                          </tr>
                        ))}
                      </tbody>
                    </Table>
                  )}
                </Card>
              </div>

              <Card className="h-fit">
                <h2 className="section-title mb-4">Details</h2>
                <dl className="space-y-4">
                  <Detail label="Contact">
                    {loan.contact_name}
                    {loan.contact_email && (
                      <a
                        href={`mailto:${loan.contact_email}`}
                        className="block text-primary-blue hover:underline"
                      >
                        {loan.contact_email}
                      </a>
                    )}
                    {loan.contact_phone && <span className="block">{loan.contact_phone}</span>}
                  </Detail>
                  <Detail label="Collect from">{formatDate(loan.needed_from)}</Detail>
                  <Detail label="Due back">{formatDate(loan.due_date)}</Detail>
                  <Detail label="Handed over">{loan.date_out ? formatDate(loan.date_out) : null}</Detail>
                  <Detail label="Fully returned">
                    {loan.returned_at ? formatDateTime(loan.returned_at) : null}
                  </Detail>
                  <Detail label="What it is for">{loan.purpose}</Detail>
                  <Detail label="Remarks">{loan.remarks}</Detail>
                  {loan.status !== "rejected" && loan.status !== "cancelled" && (
                    <Detail label="Note from the Operations Support Committee">{loan.decision_note}</Detail>
                  )}
                  <Detail label="Requested">
                    {formatDateTime(loan.created_at)}
                    {loan.requested_by_name && (
                      <span className="block text-[13px] text-ink-500">by {loan.requested_by_name}</span>
                    )}
                  </Detail>
                  <Detail label="Decided">
                    {loan.decided_at ? formatDateTime(loan.decided_at) : null}
                    {loan.decided_by_name && (
                      <span className="block text-[13px] text-ink-500">by {loan.decided_by_name}</span>
                    )}
                  </Detail>
                  <Detail label="Handed over by">{loan.issued_by_name}</Detail>
                </dl>
              </Card>
            </div>

            {dialog === "approve" && <ApproveDialog loan={loan} open onClose={close} />}
            {dialog === "reject" && <RejectDialog loan={loan} open onClose={close} />}
            {dialog === "cancel" && <CancelDialog loan={loan} open onClose={close} byManager={manager} />}
            {dialog === "issue" && <IssueDialog loan={loan} open onClose={close} />}
            {dialog === "return" && <ReturnDialog loan={loan} open onClose={close} />}
            {dialog === "edit" && <EditDialog loan={loan} open onClose={close} />}
          </>
        )}
      </QueryGate>
    </>
  );
}
