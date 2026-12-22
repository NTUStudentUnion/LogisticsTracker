import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { useCommittees } from "@/api/hooks";
import { PAGE_SIZE, type Loan, type LoanStatus } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { CommitteeCombobox } from "@/components/pickers";
import { LoanStatusBadge } from "@/components/StatusBadge";
import {
  Card,
  EmptyState,
  ErrorNote,
  SearchInput,
  LinkButton,
  PageHeader,
  Pagination,
  Row,
  RowHeading,
  Rows,
  ListSkeleton,
  cn,
  Table,
  Td,
  Th,
  Tabs,
} from "@/components/ui";
import { dueLabel, formatDate } from "@/lib/format";
import { useUrlState } from "@/lib/urlState";

const VIEWS = ["open", "requested", "approved", "out", "overdue", "closed", "all"] as const;
type View = (typeof VIEWS)[number];

const VIEW_LABELS: Record<View, string> = {
  open: "Open",
  requested: "Waiting",
  approved: "Approved",
  out: "Out on loan",
  overdue: "Overdue",
  closed: "Closed",
  all: "All",
};

/** What each tab asks the API for. */
function viewQuery(view: View): {
  open?: boolean;
  overdue?: boolean;
  status?: LoanStatus[];
  ordering?: string;
} {
  switch (view) {
    case "open":
      return { open: true, ordering: "due_date" };
    case "requested":
      return { status: ["requested"], ordering: "created_at" };
    case "approved":
      return { status: ["approved"], ordering: "needed_from" };
    case "out":
      return { status: ["on_loan", "partly_returned"], ordering: "due_date" };
    case "overdue":
      return { overdue: true, ordering: "due_date" };
    case "closed":
      return { status: ["returned", "rejected", "cancelled"] };
    case "all":
      return {};
  }
}

function itemsSummary(loan: Loan): string {
  // The quantity stays with its sign: a non-breaking space, so a number is never left on a line by itself.
  const parts = loan.lines.map((line) => `${line.item_name} ×\u00a0${line.qty}`);
  return parts.length <= 2 ? parts.join(", ") : `${parts.slice(0, 2).join(", ")} +${parts.length - 2} more`;
}

export function LoansPage() {
  const { can } = useAuth();
  const [state, set, page] = useUrlState({ view: "open", q: "", committee: "" });
  const view = (VIEWS as readonly string[]).includes(state.view) ? (state.view as View) : "open";
  const seesEveryCommittee = can("loans.view_all") || can("loans.manage");
  const committees = useCommittees();

  const loans = useQuery({
    queryKey: ["loans", view, state.q, state.committee, page],
    queryFn: () =>
      call(
        api.GET("/api/v1/loans/", {
          params: {
            query: {
              ...viewQuery(view),
              search: state.q || undefined,
              committee: state.committee ? Number(state.committee) : undefined,
              page,
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  });

  return (
    <>
      <PageHeader
        title="Loans"
        subtitle="Equipment lent to committees, from request to return."
        actions={
          (can("loans.request") || can("loans.manage")) && <LinkButton to="/loans/new">New loan</LinkButton>
        }
      />
      <Tabs
        label="Loan views"
        value={view}
        onChange={(value) => set({ view: value })}
        tabs={VIEWS.map((value) => ({ value, label: VIEW_LABELS[value] }))}
      />
      <Card padded={false}>
        <div className="flex flex-wrap gap-3 border-b border-line p-4">
          <SearchInput
            label="Search loans"
            placeholder="Contact, item or purpose"
            value={state.q}
            onChange={(event) => set({ q: event.target.value })}
          />
          {seesEveryCommittee && (
            <CommitteeCombobox
              label="Committee"
              className="sm:w-64"
              committees={committees.data}
              value={state.committee}
              onChange={(committee) => set({ committee })}
              allLabel="All committees"
            />
          )}
        </div>

        {loans.isPending && <ListSkeleton />}
        {loans.isError && (
          <div className="p-4">
            <ErrorNote error={loans.error} />
          </div>
        )}
        {loans.data && loans.data.results.length === 0 && (
          <EmptyState title="No loans here">
            {state.q || state.committee
              ? "Nothing matches those filters."
              : "There is nothing in this view yet."}
          </EmptyState>
        )}
        {loans.data && loans.data.results.length > 0 && (
          <>
            <Rows>
              {loans.data.results.map((loan) => (
                <Row key={loan.id} to={`/loans/${loan.id}`}>
                  <RowHeading
                    title={
                      <>
                        <span className="text-brand">{loan.reference}</span>
                        {seesEveryCommittee && (
                          <span className="ml-2 font-normal text-ink-muted">{loan.committee_name}</span>
                        )}
                      </>
                    }
                    aside={<LoanStatusBadge status={loan.status} overdue={loan.is_overdue} />}
                  />
                  <p className="mt-0.5">{itemsSummary(loan)}</p>
                  <p className={cn("text-sm", loan.is_overdue ? "text-danger" : "text-ink-muted")}>
                    {(loan.status === "requested" || loan.status === "approved") &&
                      `Collect from ${formatDate(loan.needed_from)}, `}
                    {loan.status === "requested" || loan.status === "approved" ? "due back " : "Due back "}
                    {formatDate(loan.due_date)}
                    {loan.is_overdue && `, ${dueLabel(loan.due_date)}`}
                  </p>
                </Row>
              ))}
            </Rows>
            <Table from="md">
              <thead>
                <tr>
                  <Th>Reference</Th>
                  {seesEveryCommittee && <Th>Committee</Th>}
                  <Th>Items</Th>
                  <Th>Collect from</Th>
                  <Th>Due back</Th>
                  <Th>Status</Th>
                </tr>
              </thead>
              <tbody>
                {loans.data.results.map((loan) => (
                  <tr key={loan.id} className="hover:bg-surface-hover">
                    <Td className="whitespace-nowrap">
                      <Link to={`/loans/${loan.id}`} className="font-semibold text-brand hover:underline">
                        {loan.reference}
                      </Link>
                    </Td>
                    {seesEveryCommittee && <Td>{loan.committee_name}</Td>}
                    <Td className="max-w-64">{itemsSummary(loan)}</Td>
                    <Td className="whitespace-nowrap">{formatDate(loan.needed_from)}</Td>
                    <Td className="whitespace-nowrap">
                      {formatDate(loan.due_date)}
                      {loan.is_overdue && (
                        <span className="block text-xs text-danger">{dueLabel(loan.due_date)}</span>
                      )}
                    </Td>
                    <Td>
                      <LoanStatusBadge status={loan.status} overdue={loan.is_overdue} />
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination
              page={page}
              count={loans.data.count}
              pageSize={PAGE_SIZE}
              onPage={(next) => set({ page: String(next) })}
            />
          </>
        )}
      </Card>
    </>
  );
}
