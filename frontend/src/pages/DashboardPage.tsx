import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { useId, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import type { Dashboard } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { NotificationIcon } from "@/components/NotificationIcon";
import { Badge, Card, EmptyState, LinkButton, PageHeader, QueryGate, cn } from "@/components/ui";
import { attentionList, dashboardSummary, moreToSee } from "@/lib/dashboard";
import { plural } from "@/lib/format";

/** A card with a heading and, optionally, the way to the whole list. */
function Panel({ title, to, children }: { title: string; to?: string; children: ReactNode }) {
  const headingId = useId();
  return (
    <Card padded={false} className="overflow-hidden">
      <section aria-labelledby={headingId}>
        <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3">
          <h2 id={headingId} className="section-title">
            {title}
          </h2>
          {to && (
            <Link to={to} className="text-sm font-medium text-brand hover:underline">
              View all
            </Link>
          )}
        </div>
        {children}
      </section>
    </Card>
  );
}

/** A count that links to what it counts. */
function CountRow({
  to,
  label,
  note,
  value,
  alert = false,
}: {
  to: string;
  label: string;
  note?: string;
  value: number;
  alert?: boolean;
}) {
  return (
    <li>
      <Link
        to={to}
        className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-surface-hover focus-visible:-outline-offset-2"
      >
        <span className="min-w-0">
          <span className="block">{label}</span>
          {note && <span className="block text-sm text-ink-muted">{note}</span>}
        </span>
        <span
          className={cn(
            "font-heading text-2xl font-black tabular-nums",
            alert && value > 0 ? "text-danger" : "text-brand",
          )}
        >
          {value}
        </span>
      </Link>
    </li>
  );
}

const chipLink = "relative z-10 inline-flex items-center rounded-full pointer-coarse:min-h-[32px]";

/** The life of a loan from left to right: asked for, approved, out. Each count opens that list. */
function LoanFlow({ loans }: { loans: NonNullable<Dashboard["loans"]> }) {
  const stages = [
    { label: "Waiting for a decision", value: loans.waiting, to: "/loans?view=requested" },
    { label: "Approved, to hand over", value: loans.to_hand_over, to: "/loans?view=approved" },
    { label: "Out on loan", value: loans.out, to: "/loans?view=out" },
  ];
  return (
    <Panel title="Loans" to="/loans">
      <ol className="grid grid-cols-3 divide-x divide-line">
        {stages.map((stage, index) => (
          <li key={stage.to} className="relative p-4 hover:bg-surface-hover sm:px-6">
            {index > 0 && (
              <span
                aria-hidden
                className="absolute top-8 -left-3 grid size-6 place-items-center rounded-full border border-line bg-surface text-ink-muted"
              >
                <ChevronRight className="size-4" />
              </span>
            )}
            {/* The link is stretched over the whole column; the badges below sit above it. */}
            <Link to={stage.to} className="block after:absolute after:inset-0">
              <span className="block font-heading text-4xl font-black text-brand tabular-nums">
                {stage.value}
              </span>
              <span className="block text-sm text-ink-muted">{stage.label}</span>
            </Link>
            {stage.to === "/loans?view=out" && (loans.overdue > 0 || loans.due_soon > 0) && (
              <p className="mt-2 flex flex-wrap gap-1.5">
                {loans.overdue > 0 && (
                  <Link to="/loans?view=overdue" className={chipLink}>
                    <Badge tone="coral">{loans.overdue} overdue</Badge>
                  </Link>
                )}
                {loans.due_soon > 0 && (
                  <Link to="/loans?view=out" className={chipLink}>
                    <Badge tone="yellow">{loans.due_soon} due soon</Badge>
                  </Link>
                )}
              </p>
            )}
          </li>
        ))}
      </ol>
    </Panel>
  );
}

function NeedsAttention({ data }: { data: Dashboard }) {
  const entries = attentionList(data);
  const more = moreToSee(data);
  return (
    <Panel title="Needs attention">
      {entries.length === 0 ? (
        <EmptyState title="Nothing needs you right now">
          Overdue loans, requests waiting for a decision and loans to hand over show up here.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-line">
          {entries.map((entry) => (
            <li key={entry.id}>
              <Link
                to={entry.to}
                className="flex items-center gap-3 px-5 py-3 hover:bg-surface-hover focus-visible:-outline-offset-2"
              >
                <NotificationIcon tone={entry.tone} />
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">{entry.title}</span>
                  <span className="block text-sm text-ink-muted">{entry.detail}</span>
                </span>
                <ChevronRight className="size-4 shrink-0 text-ink-muted" aria-hidden />
              </Link>
            </li>
          ))}
        </ul>
      )}
      {more.length > 0 && (
        <p className="flex flex-wrap gap-x-5 gap-y-1 border-t border-line px-5 py-3">
          {more.map(({ to, label }) => (
            <Link key={to} to={to} className="text-sm font-medium text-brand hover:underline">
              {label}
            </Link>
          ))}
        </p>
      )}
    </Panel>
  );
}

export function DashboardPage() {
  const { user, can } = useAuth();
  const dashboard = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => call(api.GET("/api/v1/dashboard/")),
    refetchInterval: 60_000,
  });
  const data = dashboard.data;

  const canRequestLoan = can("loans.request") || can("loans.manage");
  const canRequestStorage = can("storage.request") || can("storage.manage");
  const lowStock = can("inventory.view") && data?.inventory?.low_stock_count ? data.inventory : null;
  const main = data && (data.loans || data.storage);

  return (
    <>
      <PageHeader
        title="Dashboard"
        subtitle={`Welcome back, ${user?.display_name ?? ""}. ${data ? dashboardSummary(data) : ""}`}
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
        {data && (
          <div className="space-y-6">
            {data.loans && <LoanFlow loans={data.loans} />}

            <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3">
              {main && (
                <div className="lg:col-span-2">
                  <NeedsAttention data={data} />
                </div>
              )}
              <div className="space-y-6">
                {data.storage && (
                  <Panel title="Storage" to="/storage">
                    <ul className="divide-y divide-line">
                      <CountRow
                        to="/storage?tab=requests&view=requested"
                        label="Requests waiting"
                        value={data.storage.waiting}
                      />
                      <CountRow
                        to="/storage?tab=stored"
                        label="Items in storage"
                        note={plural(data.storage.stored_qty, "unit")}
                        value={data.storage.stored_items}
                      />
                      <CountRow
                        to="/storage?tab=stored"
                        label="Past removal date"
                        value={data.storage.past_removal}
                        alert
                      />
                    </ul>
                  </Panel>
                )}
                {lowStock && (
                  <Panel title="Low on stock" to="/inventory">
                    <ul className="divide-y divide-line">
                      {lowStock.low_stock.map((item) => (
                        <li key={item.id}>
                          <Link
                            to={`/inventory/${item.id}`}
                            className="flex items-center justify-between gap-3 px-5 py-3 hover:bg-surface-hover focus-visible:-outline-offset-2"
                          >
                            <span className="min-w-0">
                              <span className="block font-medium">{item.name}</span>
                              <span className="block text-sm text-ink-muted">{item.location_name}</span>
                            </span>
                            <span className="shrink-0 font-medium text-danger">{item.in_room} usable</span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </Panel>
                )}
              </div>
            </div>

            {!data.loans && !data.storage && !data.inventory && (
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
