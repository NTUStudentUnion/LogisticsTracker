import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { useCommittees } from "@/api/hooks";
import { PAGE_SIZE, type StorageStatus } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { DirectionBadge, StorageStatusBadge } from "@/components/StatusBadge";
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
  Tabs,
  Td,
  Th,
} from "@/components/ui";
import { formatDate } from "@/lib/format";
import { useUrlState } from "@/lib/urlState";

const TABS = ["requests", "stored"] as const;
type Tab = (typeof TABS)[number];

const VIEWS = ["open", "requested", "approved", "completed", "closed", "all"] as const;
type View = (typeof VIEWS)[number];
const VIEW_LABELS: Record<View, string> = {
  open: "Open",
  requested: "Waiting",
  approved: "Approved",
  completed: "Completed",
  closed: "Rejected or cancelled",
  all: "All",
};

function viewQuery(view: View): { open?: boolean; status?: StorageStatus[] } {
  switch (view) {
    case "open":
      return { open: true };
    case "requested":
      return { status: ["requested"] };
    case "approved":
      return { status: ["approved"] };
    case "completed":
      return { status: ["completed"] };
    case "closed":
      return { status: ["rejected", "cancelled"] };
    case "all":
      return {};
  }
}

function Filters({
  q,
  committee,
  onChange,
  showCommittee,
}: {
  q: string;
  committee: string;
  onChange: (patch: { q?: string; committee?: string }) => void;
  showCommittee: boolean;
}) {
  const committees = useCommittees();
  return (
    <div className="flex flex-wrap gap-3 border-b border-line p-4">
      <div className="relative min-w-56 flex-1">
        <Search className="pointer-events-none absolute top-2.5 left-3 size-4 text-ink-muted" aria-hidden />
        <Input
          type="search"
          aria-label="Search"
          placeholder="Search by item or contact"
          className="pl-9"
          value={q}
          onChange={(event) => onChange({ q: event.target.value })}
        />
      </div>
      {showCommittee && (
        <Select
          aria-label="Committee"
          className="w-56"
          value={committee}
          onChange={(event) => onChange({ committee: event.target.value })}
        >
          <option value="">All committees</option>
          {committees.data?.map((option) => (
            <option key={option.id} value={option.id}>
              {option.name}
            </option>
          ))}
        </Select>
      )}
    </div>
  );
}

function RequestsTab({ showCommittee }: { showCommittee: boolean }) {
  const [state, set, page] = useUrlState({ tab: "requests", view: "open", q: "", committee: "" });
  const view = (VIEWS as readonly string[]).includes(state.view) ? (state.view as View) : "open";

  const entries = useQuery({
    queryKey: ["storage-entries", view, state.q, state.committee, page],
    queryFn: () =>
      call(
        api.GET("/api/v1/storage/entries/", {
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
      <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Request views">
        {VIEWS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={view === value}
            onClick={() => set({ view: value })}
            className={
              view === value
                ? "rounded-full border border-brand-solid bg-brand-solid px-3 py-1 text-[13px] font-medium text-on-brand"
                : "rounded-full border border-line-strong bg-surface px-3 py-1 text-[13px] font-medium text-ink-muted hover:bg-surface-hover"
            }
          >
            {VIEW_LABELS[value]}
          </button>
        ))}
      </div>
      <Card padded={false}>
        <Filters q={state.q} committee={state.committee} onChange={set} showCommittee={showCommittee} />
        {entries.isPending && <Spinner />}
        {entries.isError && (
          <div className="p-4">
            <ErrorNote error={entries.error} />
          </div>
        )}
        {entries.data && entries.data.results.length === 0 && (
          <EmptyState title="No storage requests here">
            {state.q || state.committee
              ? "Nothing matches those filters."
              : "There is nothing in this view yet."}
          </EmptyState>
        )}
        {entries.data && entries.data.results.length > 0 && (
          <>
            <Table>
              <thead>
                <tr>
                  <Th>Reference</Th>
                  {showCommittee && <Th>Committee</Th>}
                  <Th>Item</Th>
                  <Th>Type</Th>
                  <Th>Location</Th>
                  <Th>Expected removal</Th>
                  <Th>Status</Th>
                </tr>
              </thead>
              <tbody>
                {entries.data.results.map((entry) => (
                  <tr key={entry.id} className="hover:bg-surface-hover">
                    <Td>
                      <Link
                        to={`/storage/requests/${entry.id}`}
                        className="font-semibold text-brand hover:underline"
                      >
                        {entry.reference}
                      </Link>
                    </Td>
                    {showCommittee && <Td>{entry.committee_name}</Td>}
                    <Td>
                      {entry.name} × {entry.qty}
                    </Td>
                    <Td>
                      <DirectionBadge direction={entry.direction} />
                    </Td>
                    <Td>{entry.location_name}</Td>
                    <Td className="whitespace-nowrap">
                      {entry.remove_by ? formatDate(entry.remove_by) : "–"}
                      {entry.days_past_removal > 0 && entry.status === "completed" && (
                        <span className="block text-xs text-danger">{entry.days_past_removal} days past</span>
                      )}
                    </Td>
                    <Td>
                      <StorageStatusBadge status={entry.status} />
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination
              page={page}
              count={entries.data.count}
              pageSize={PAGE_SIZE}
              onPage={(next) => set({ page: String(next) })}
            />
          </>
        )}
      </Card>
    </>
  );
}

function StoredTab({ showCommittee, canRequest }: { showCommittee: boolean; canRequest: boolean }) {
  const [state, set] = useUrlState({ tab: "requests", q: "", committee: "" });
  const items = useQuery({
    queryKey: ["storage-items", state.q, state.committee],
    queryFn: () =>
      call(
        api.GET("/api/v1/storage/items/", {
          params: {
            query: {
              search: state.q || undefined,
              committee: state.committee ? Number(state.committee) : undefined,
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
  });

  return (
    <Card padded={false}>
      <Filters q={state.q} committee={state.committee} onChange={set} showCommittee={showCommittee} />
      {items.isPending && <Spinner />}
      {items.isError && (
        <div className="p-4">
          <ErrorNote error={items.error} />
        </div>
      )}
      {items.data && items.data.length === 0 && (
        <EmptyState title="Nothing in storage">
          {state.q || state.committee
            ? "Nothing matches those filters."
            : "No committee has items stored right now."}
        </EmptyState>
      )}
      {items.data && items.data.length > 0 && (
        <Table>
          <thead>
            <tr>
              {showCommittee && <Th>Committee</Th>}
              <Th>Item</Th>
              <Th>Location</Th>
              <Th align="right">In storage</Th>
              <Th>Last put in</Th>
              {canRequest && <Th />}
            </tr>
          </thead>
          <tbody>
            {items.data.map((item) => {
              const preset = new URLSearchParams({
                direction: "took_out",
                committee: String(item.committee),
                location: String(item.location),
                name: item.name,
              });
              return (
                <tr
                  key={`${item.committee}-${item.location}-${item.name}`}
                  className="hover:bg-surface-hover"
                >
                  {showCommittee && <Td>{item.committee_name}</Td>}
                  <Td className="font-medium">{item.name}</Td>
                  <Td>{item.location_name}</Td>
                  <Td align="right" className="font-semibold">
                    {item.stored_qty}
                  </Td>
                  <Td className="whitespace-nowrap">
                    {item.last_put_in ? formatDate(item.last_put_in) : "–"}
                  </Td>
                  {canRequest && (
                    <Td align="right">
                      <Link
                        to={`/storage/new?${preset.toString()}`}
                        className="text-[13px] font-medium text-brand hover:underline"
                      >
                        Request take-out
                      </Link>
                    </Td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
    </Card>
  );
}

export function StoragePage() {
  const { can } = useAuth();
  const [state, set] = useUrlState({ tab: "requests" });
  const tab: Tab = (TABS as readonly string[]).includes(state.tab) ? (state.tab as Tab) : "requests";
  const showCommittee = can("storage.view_all") || can("storage.manage");
  const canRequest = can("storage.request") || can("storage.manage");

  return (
    <>
      <PageHeader
        title="Storage"
        subtitle="Items other committees keep in the store room."
        actions={canRequest && <LinkButton to="/storage/new">New storage request</LinkButton>}
      />
      <Tabs
        label="Storage sections"
        value={tab}
        onChange={(value) => set({ tab: value })}
        tabs={[
          { value: "requests", label: "Requests and records" },
          { value: "stored", label: "Items in storage" },
        ]}
      />
      {tab === "requests" ? (
        <RequestsTab showCommittee={showCommittee} />
      ) : (
        <StoredTab showCommittee={showCommittee} canRequest={canRequest} />
      )}
    </>
  );
}
