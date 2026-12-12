import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { useCommittees, useLocations } from "@/api/hooks";
import { PAGE_SIZE, type Item } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ItemThumb } from "@/components/ItemThumb";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Input,
  PageHeader,
  Pagination,
  Select,
  Spinner,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { useUrlState } from "@/lib/urlState";
import { ItemDialog } from "./ItemDialog";

export function InventoryPage() {
  const { can } = useAuth();
  const manage = can("inventory.manage");
  const [state, set, page] = useUrlState({ q: "", owner: "", location: "", show: "active" });
  const committees = useCommittees();
  const locations = useLocations();
  const [editing, setEditing] = useState<Item | "new" | null>(null);
  // Anything other than the default view counts as a filter, for the empty-state wording.
  const filtered = Boolean(state.q || state.owner || state.location || state.show !== "active");

  const items = useQuery({
    queryKey: ["items", state.q, state.owner, state.location, state.show, page],
    queryFn: () =>
      call(
        api.GET("/api/v1/items/", {
          params: {
            query: {
              search: state.q || undefined,
              owner: state.owner ? Number(state.owner) : undefined,
              location: state.location ? Number(state.location) : undefined,
              is_active: state.show === "retired" ? false : state.show === "active" ? true : undefined,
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
        title="Inventory"
        subtitle="Union equipment, and how much of each can be borrowed right now."
        actions={manage && <Button onClick={() => setEditing("new")}>Add equipment</Button>}
      />
      <Card padded={false}>
        <div className="flex flex-wrap gap-3 border-b border-line p-4">
          <div className="relative min-w-56 flex-1">
            <Search
              className="pointer-events-none absolute top-2.5 left-3 size-4 text-ink-muted"
              aria-hidden
            />
            <Input
              type="search"
              aria-label="Search equipment"
              placeholder="Search equipment"
              className="pl-9"
              value={state.q}
              onChange={(event) => set({ q: event.target.value })}
            />
          </div>
          <Select
            aria-label="Owner"
            className="w-48"
            value={state.owner}
            onChange={(event) => set({ owner: event.target.value })}
          >
            <option value="">All owners</option>
            {committees.data?.map((committee) => (
              <option key={committee.id} value={committee.id}>
                {committee.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Location"
            className="w-48"
            value={state.location}
            onChange={(event) => set({ location: event.target.value })}
          >
            <option value="">All locations</option>
            {locations.data?.map((location) => (
              <option key={location.id} value={location.id}>
                {location.name}
              </option>
            ))}
          </Select>
          {manage && (
            <Select
              aria-label="Show"
              className="w-36"
              value={state.show}
              onChange={(event) => set({ show: event.target.value })}
            >
              <option value="active">In use</option>
              <option value="retired">Retired</option>
              <option value="all">Both</option>
            </Select>
          )}
        </div>

        {items.isPending && <Spinner />}
        {items.isError && (
          <div className="p-4">
            <ErrorNote error={items.error} />
          </div>
        )}
        {items.data && items.data.results.length === 0 && (
          <EmptyState title={filtered ? "No equipment found" : "No equipment yet"}>
            {filtered
              ? "Nothing matches those filters."
              : manage
                ? "Add the first item with the button above."
                : "The Operations Support Committee has not added any equipment yet."}
          </EmptyState>
        )}
        {items.data && items.data.results.length > 0 && (
          <>
            <Table>
              <thead>
                <tr>
                  <Th>Item</Th>
                  <Th>Belongs to</Th>
                  <Th>Location</Th>
                  <Th align="right">Owned</Th>
                  <Th align="right">On loan</Th>
                  <Th align="right">Damaged</Th>
                  <Th align="right">In the room</Th>
                  <Th align="right">Available</Th>
                  {manage && <Th />}
                </tr>
              </thead>
              <tbody>
                {items.data.results.map((item) => (
                  <tr key={item.id} className="hover:bg-surface-hover">
                    <Td className="font-medium">
                      <div className="flex items-start gap-3">
                        <ItemThumb src={item.cover} name={item.name} />
                        <div className="min-w-0 pt-0.5">
                          <Link to={`/inventory/${item.id}`} className="text-brand hover:underline">
                            {item.name}
                          </Link>
                          {!item.is_active && (
                            <span className="ml-2">
                              <Badge tone="neutral">Retired</Badge>
                            </span>
                          )}
                          {item.remarks && (
                            <span className="block text-xs font-normal text-ink-muted">{item.remarks}</span>
                          )}
                        </div>
                      </div>
                    </Td>
                    <Td>{item.owner_name}</Td>
                    <Td>{item.location_name}</Td>
                    <Td align="right">{item.owned_qty}</Td>
                    <Td align="right">{item.on_loan}</Td>
                    <Td align="right" className={item.damaged_qty ? "text-danger" : undefined}>
                      {item.damaged_qty}
                    </Td>
                    <Td align="right">{item.in_room}</Td>
                    <Td align="right" className="font-semibold">
                      {item.available}
                      {item.reserved > 0 && (
                        <span className="block text-xs font-normal text-ink-muted">
                          {item.reserved} reserved
                        </span>
                      )}
                    </Td>
                    {manage && (
                      <Td align="right">
                        <Button variant="ghost" size="sm" onClick={() => setEditing(item)}>
                          Edit
                        </Button>
                      </Td>
                    )}
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination
              page={page}
              count={items.data.count}
              pageSize={PAGE_SIZE}
              onPage={(next) => set({ page: String(next) })}
            />
          </>
        )}
      </Card>
      {editing && <ItemDialog item={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </>
  );
}
