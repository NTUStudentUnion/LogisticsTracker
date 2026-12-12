import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import type { LoanStatus } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { LoanStatusBadge } from "@/components/StatusBadge";
import { Card, EmptyState, LinkButton, PageHeader, QueryGate, cn } from "@/components/ui";
import { formatDate, plural } from "@/lib/format";

function Stat({
  label,
  value,
  to,
  tone = "default",
}: {
  label: string;
  value: number;
  to: string;
  tone?: "default" | "alert";
}) {
  return (
    <Link
      to={to}
      className={cn(
        "block rounded-card border bg-surface p-4 shadow-card transition-colors hover:bg-surface-hover",
        tone === "alert" && value > 0 ? "border-tone-coral-line" : "border-line",
      )}
    >
      <span
        className={cn(
          "block font-heading text-3xl font-black",
          tone === "alert" && value > 0 ? "text-danger" : "text-brand",
        )}
      >
        {value}
      </span>
      <span className="mt-1 block text-[13px] text-ink-muted">{label}</span>
    </Link>
  );
}

function ListCard({ title, to, children }: { title: string; to?: string; children: React.ReactNode }) {
  return (
    <Card padded={false}>
      <div className="flex items-center justify-between border-b border-line px-5 py-3">
        <h2 className="section-title">{title}</h2>
        {to && (
          <Link to={to} className="text-[13px] font-medium text-brand hover:underline">
            View all
          </Link>
        )}
      </div>
      {children}
    </Card>
  );
}

export function DashboardPage() {
  const { user, can, canAny } = useAuth();
  const dashboard = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => call(api.GET("/api/v1/dashboard/")),
    refetchInterval: 60_000,
  });

  const canRequestLoan = can("loans.request") || can("loans.manage");
  const canRequestStorage = can("storage.request") || can("storage.manage");

  return (
    <>
      <PageHeader
        title="Dashboard"
        subtitle={`Welcome back, ${user?.display_name ?? ""}.`}
        actions={
          <>
            {canRequestLoan && <LinkButton to="/loans/new">New loan</LinkButton>}
            {canRequestStorage && (
              <LinkButton to="/storage/new" variant="secondary">
                New storage request
              </LinkButton>
            )}
          </>
        }
      />
      <QueryGate query={dashboard}>
        {dashboard.data && (
          <div className="space-y-6">
            {dashboard.data.loans && (
              <section aria-labelledby="loans-heading">
                <h2 id="loans-heading" className="section-title mb-3">
                  Loans
                </h2>
                <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
                  <Stat
                    label="Waiting for a decision"
                    value={dashboard.data.loans.waiting}
                    to="/loans?view=requested"
                  />
                  <Stat
                    label="Approved, to hand over"
                    value={dashboard.data.loans.to_hand_over}
                    to="/loans?view=approved"
                  />
                  <Stat label="Out on loan" value={dashboard.data.loans.out} to="/loans?view=out" />
                  <Stat label="Due back soon" value={dashboard.data.loans.due_soon} to="/loans?view=out" />
                  <Stat
                    label="Overdue"
                    value={dashboard.data.loans.overdue}
                    to="/loans?view=overdue"
                    tone="alert"
                  />
                </div>
              </section>
            )}

            <div className="grid gap-6 lg:grid-cols-2">
              {dashboard.data.loans && (
                <ListCard title="Overdue loans" to="/loans?view=overdue">
                  {dashboard.data.loans.overdue_list.length === 0 ? (
                    <EmptyState title="Nothing overdue">
                      Every loan that is out is within its due date.
                    </EmptyState>
                  ) : (
                    <ul className="divide-y divide-line">
                      {dashboard.data.loans.overdue_list.map((loan) => (
                        <li key={loan.id}>
                          <Link
                            to={`/loans/${loan.id}`}
                            className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-surface-hover"
                          >
                            <span>
                              <span className="block font-medium">
                                {loan.reference} · {loan.committee_name}
                              </span>
                              <span className="block text-[13px] text-ink-muted">
                                Due {formatDate(loan.due_date)} · {plural(loan.days_overdue, "day")} late
                              </span>
                            </span>
                            <LoanStatusBadge status={loan.status as LoanStatus} overdue />
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </ListCard>
              )}

              {dashboard.data.loans && (
                <ListCard title="Loan requests waiting" to="/loans?view=requested">
                  {dashboard.data.loans.waiting_list.length === 0 ? (
                    <EmptyState title="No requests waiting" />
                  ) : (
                    <ul className="divide-y divide-line">
                      {dashboard.data.loans.waiting_list.map((loan) => (
                        <li key={loan.id}>
                          <Link
                            to={`/loans/${loan.id}`}
                            className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-surface-hover"
                          >
                            <span className="font-medium">
                              {loan.reference} · {loan.committee_name}
                            </span>
                            <span className="text-[13px] text-ink-muted">
                              Due back {formatDate(loan.due_date)}
                            </span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </ListCard>
              )}
            </div>

            {dashboard.data.storage && (
              <section aria-labelledby="storage-heading">
                <h2 id="storage-heading" className="section-title mb-3">
                  Storage
                </h2>
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Stat
                    label="Requests waiting"
                    value={dashboard.data.storage.waiting}
                    to="/storage?tab=requests&view=requested"
                  />
                  <Stat
                    label="Items in storage"
                    value={dashboard.data.storage.stored_items}
                    to="/storage?tab=stored"
                  />
                  <Stat
                    label="Units in storage"
                    value={dashboard.data.storage.stored_qty}
                    to="/storage?tab=stored"
                  />
                  <Stat
                    label="Past removal date"
                    value={dashboard.data.storage.past_removal}
                    to="/storage?tab=stored"
                    tone="alert"
                  />
                </div>
                {dashboard.data.storage.waiting_list.length > 0 && (
                  <Card padded={false} className="mt-4">
                    <ul className="divide-y divide-line">
                      {dashboard.data.storage.waiting_list.map((entry) => (
                        <li key={entry.id}>
                          <Link
                            to={`/storage/requests/${entry.id}`}
                            className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-surface-hover"
                          >
                            <span className="font-medium">
                              {entry.reference} · {entry.committee_name}
                            </span>
                            <span className="text-[13px] text-ink-muted">
                              {entry.direction === "put_in" ? "Put in" : "Take out"} {entry.qty} ×{" "}
                              {entry.name}
                            </span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
              </section>
            )}

            {dashboard.data.inventory &&
              canAny("inventory.view") &&
              dashboard.data.inventory.low_stock_count > 0 && (
                <ListCard title="Low on stock" to="/inventory">
                  <ul className="divide-y divide-line">
                    {dashboard.data.inventory.low_stock.map((item) => (
                      <li key={item.id} className="flex items-center justify-between px-5 py-3">
                        <span>
                          <span className="font-medium">{item.name}</span>
                          <span className="ml-2 text-[13px] text-ink-muted">{item.location_name}</span>
                        </span>
                        <span className="font-medium text-danger">{item.in_room} usable</span>
                      </li>
                    ))}
                  </ul>
                </ListCard>
              )}

            {!dashboard.data.loans && !dashboard.data.storage && !dashboard.data.inventory && (
              <Card>
                <EmptyState title="Nothing to show yet">
                  Your role does not include access to loans, storage or inventory. Ask the Operations Support
                  Committee if you need it.
                </EmptyState>
              </Card>
            )}
          </div>
        )}
      </QueryGate>
    </>
  );
}
