import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { useCommittees } from "@/api/hooks";
import { PAGE_SIZE, type Loan, type LoanStatus } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { LoanStatusBadge } from "@/components/StatusBadge";
import {
  Card,
  EmptyState,
  ErrorNote,
  Input,
  LinkButton,
  PageHeader,
  Pagination,
  Select,
  Spinner,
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
  const parts = loan.lines.map((line) => `${line.item_name} × ${line.qty}`);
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
          <div className="relative min-w-56 flex-1">
            <Search className="pointer-events-none absolute top-2.5 left-3 size-4 text-ink-300" aria-hidden />
            <Input
              type="search"
              aria-label="Search loans"
              placeholder="Search by contact, item or purpose"
              className="pl-9"
              value={state.q}
              onChange={(event) => set({ q: event.target.value })}
            />
          </div>
          {seesEveryCommittee && (
            <Select
              aria-label="Committee"
              className="w-56"
              value={state.committee}
              onChange={(event) => set({ committee: event.target.value })}
            >
              <option value="">All committees</option>
              {committees.data?.map((committee) => (
                <option key={committee.id} value={committee.id}>
                  {committee.name}
                </option>
              ))}
            </Select>
          )}
        </div>

        {loans.isPending && <Spinner />}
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
            <Table>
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
                  <tr key={loan.id} className="hover:bg-blue-50">
                    <Td>
                      <Link
                        to={`/loans/${loan.id}`}
                        className="font-semibold text-primary-blue hover:underline"
                      >
                        {loan.reference}
                      </Link>
                    </Td>
                    {seesEveryCommittee && <Td>{loan.committee_name}</Td>}
                    <Td className="max-w-64">{itemsSummary(loan)}</Td>
                    <Td className="whitespace-nowrap">{formatDate(loan.needed_from)}</Td>
                    <Td className="whitespace-nowrap">
                      {formatDate(loan.due_date)}
                      {loan.is_overdue && (
                        <span className="block text-xs text-primary-red">{dueLabel(loan.due_date)}</span>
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
