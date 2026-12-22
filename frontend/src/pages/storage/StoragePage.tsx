import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { useCommittees } from "@/api/hooks";
import { PAGE_SIZE, type StorageStatus, type StoredItem } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { CommitteeCombobox } from "@/components/pickers";
import { DirectionBadge, StorageStatusBadge } from "@/components/StatusBadge";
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
      <SearchInput
        label="Search"
        placeholder="Search by item or contact"
        value={q}
        onChange={(event) => onChange({ q: event.target.value })}
      />
      {showCommittee && (
        <CommitteeCombobox
          label="Committee"
          className="sm:w-64"
          committees={committees.data}
          value={committee}
          onChange={(next) => onChange({ committee: next })}
          allLabel="All committees"
        />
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
      {/* One line that scrolls sideways; the padding keeps the focus ring from being cut off. */}
      <div
        className="-mx-1 mb-2 flex [scrollbar-width:none] gap-2 overflow-x-auto p-1"
        role="group"
        aria-label="Request views"
      >
        {VIEWS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={view === value}
            onClick={() => set({ view: value })}
            className={
              view === value
                ? "shrink-0 rounded-full border border-brand-solid bg-brand-solid px-3 py-1 text-sm font-medium whitespace-nowrap text-on-brand pointer-coarse:min-h-[36px]"
                : "shrink-0 rounded-full border border-line-strong bg-surface px-3 py-1 text-sm font-medium whitespace-nowrap text-ink-muted hover:bg-surface-hover pointer-coarse:min-h-[36px]"
            }
          >
            {VIEW_LABELS[value]}
          </button>
        ))}
      </div>
      <Card padded={false}>
        <Filters q={state.q} committee={state.committee} onChange={set} showCommittee={showCommittee} />
        {entries.isPending && <ListSkeleton />}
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
            <Rows>
              {entries.data.results.map((entry) => (
                <Row key={entry.id} to={`/storage/requests/${entry.id}`}>
                  <RowHeading
                    title={
                      <>
                        <span className="text-brand">{entry.reference}</span>
                        {showCommittee && (
                          <span className="ml-2 font-normal text-ink-muted">{entry.committee_name}</span>
                        )}
                      </>
                    }
                    aside={<StorageStatusBadge status={entry.status} />}
                  />
                  <p className="mt-0.5">
                    {entry.name} × {entry.qty}
                  </p>
                  <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-ink-muted">
                    <DirectionBadge direction={entry.direction} />
                    {entry.location_name}
                  </p>
                  {entry.remove_by && (
                    <p className="text-sm text-ink-muted">
                      Expected removal {formatDate(entry.remove_by)}
                      {entry.days_past_removal > 0 && entry.status === "completed" && (
                        <span className="text-danger">, {entry.days_past_removal} days past</span>
                      )}
                    </p>
                  )}
                </Row>
              ))}
            </Rows>
            <Table from="md">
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
                    <Td className="whitespace-nowrap">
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

/** The new-request form, filled in with what is being taken out. */
function takeOutPath(item: StoredItem): string {
  const preset = new URLSearchParams({
    direction: "took_out",
    committee: String(item.committee),
    location: String(item.location),
    name: item.name,
  });
  return `/storage/new?${preset.toString()}`;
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
      {items.isPending && <ListSkeleton />}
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
        <Rows>
          {items.data.map((item) => (
            <Row key={`${item.committee}-${item.location}-${item.name}`}>
              <RowHeading
                title={item.name}
                aside={<span className="text-lg font-semibold tabular-nums">{item.stored_qty}</span>}
              />
              <p className="text-sm text-ink-muted">
                {showCommittee && `${item.committee_name}, `}
                {item.location_name}
                {item.last_put_in && `, last put in ${formatDate(item.last_put_in)}`}
              </p>
              {canRequest && (
                <Link
                  to={takeOutPath(item)}
                  className="mt-1 inline-flex min-h-[36px] items-center text-sm font-medium text-brand hover:underline"
                >
                  Request take-out
                </Link>
              )}
            </Row>
          ))}
        </Rows>
      )}
      {items.data && items.data.length > 0 && (
        <Table from="md">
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
                      <Link to={takeOutPath(item)} className="text-sm font-medium text-brand hover:underline">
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
