import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, call } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import { Lifecycle } from "@/components/Lifecycle";
import { LoanStatusBadge } from "@/components/StatusBadge";
import {
  Button,
  Card,
  Detail,
  EmptyState,
  Notice,
  PageHeader,
  QueryGate,
  Row,
  RowHeading,
  Rows,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { dueLabel, formatDate, formatDateTime } from "@/lib/format";
import { loanSteps } from "@/lib/lifecycle";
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
        <Link to="/loans" className="text-sm font-medium text-brand hover:underline">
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
              <Notice tone="alert" role="alert" className="mb-4">
                This loan is <strong>{dueLabel(loan.due_date)}</strong>. It was due back on{" "}
                {formatDate(loan.due_date)}.
              </Notice>
            )}
            {loan.status === "requested" && !manager && (
              <Notice tone="warning" className="mb-4">
                Your request is waiting for the Operations Support Committee. You will get an email as soon as
                it is decided.
              </Notice>
            )}
            {(loan.status === "rejected" || loan.status === "cancelled") && loan.decision_note && (
              <Notice
                tone="danger"
                title={loan.status === "rejected" ? "Reason for rejection" : "Note"}
                className="mb-4"
              >
                <p className="whitespace-pre-line">{loan.decision_note}</p>
              </Notice>
            )}

            <Card className="mb-6">
              <Lifecycle label="Progress of this loan" steps={loanSteps(loan)} />
            </Card>

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
              <div className="space-y-6 lg:col-span-2">
                <Card padded={false}>
                  <h2 className="section-title border-b border-line px-5 py-3">Items</h2>
                  <Rows>
                    {loan.lines.map((line) => (
                      <Row key={line.id}>
                        <RowHeading
                          title={<span className="font-medium">{line.item_name}</span>}
                          aside={<span className="font-semibold tabular-nums">× {line.qty}</span>}
                        />
                        <p className="text-sm text-ink-muted">{line.location_name}</p>
                        {(loan.status === "on_loan" || loan.status === "partly_returned") && (
                          <p className="text-sm text-ink-muted">
                            {line.returned_qty} returned, {line.outstanding} still out
                          </p>
                        )}
                      </Row>
                    ))}
                  </Rows>
                  <Table from="md">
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

                {/* Nothing can have come back from a loan that was never handed over. */}
                {(loan.date_out || loan.returns.length > 0) && (
                  <Card padded={false}>
                    <h2 className="section-title border-b border-line px-5 py-3">Returns</h2>
                    {loan.returns.length === 0 ? (
                      <EmptyState title="Nothing returned yet" />
                    ) : (
                      <>
                        <Rows>
                          {loan.returns.map((record) => (
                            <Row key={record.id}>
                              <RowHeading
                                title={<span className="font-medium">{record.item_name}</span>}
                                aside={<span className="font-semibold tabular-nums">× {record.qty}</span>}
                              />
                              <p className="text-sm text-ink-muted">
                                {formatDate(record.date)}, {record.condition_name}
                                {record.recorded_by_name && `, by ${record.recorded_by_name}`}
                              </p>
                              {record.remarks && <p className="text-sm">{record.remarks}</p>}
                            </Row>
                          ))}
                        </Rows>
                        <Table from="md">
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
                                    <span className="block text-xs text-ink-muted">
                                      by {record.recorded_by_name}
                                    </span>
                                  )}
                                </Td>
                              </tr>
                            ))}
                          </tbody>
                        </Table>
                      </>
                    )}
                  </Card>
                )}
              </div>

              <Card className="h-fit">
                <h2 className="section-title mb-4">Details</h2>
                <dl className="space-y-4">
                  <Detail label="Contact">
                    {loan.contact_name}
                    {loan.contact_email && (
                      <a href={`mailto:${loan.contact_email}`} className="block text-brand hover:underline">
                        {loan.contact_email}
                      </a>
                    )}
                    {loan.contact_phone && <span className="block">{loan.contact_phone}</span>}
                  </Detail>
                  <Detail label="Collect from">{formatDate(loan.needed_from)}</Detail>
                  <Detail label="Due back">{formatDate(loan.due_date)}</Detail>
                  <Detail label="What it is for">{loan.purpose}</Detail>
                  <Detail label="Remarks">{loan.remarks}</Detail>
                  {loan.status !== "rejected" && loan.status !== "cancelled" && (
                    <Detail label="Note from the Operations Support Committee">{loan.decision_note}</Detail>
                  )}
                  {/* A cancelled loan's rail cannot say when or by whom it was last decided. */}
                  {loan.status === "cancelled" && (
                    <Detail label="Last decision">
                      {loan.decided_at ? formatDateTime(loan.decided_at) : null}
                      {loan.decided_by_name && (
                        <span className="block text-sm text-ink-muted">by {loan.decided_by_name}</span>
                      )}
                    </Detail>
                  )}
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
