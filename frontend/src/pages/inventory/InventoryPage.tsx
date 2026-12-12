import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation, useCommittees, useLocations } from "@/api/hooks";
import { PAGE_SIZE, type Item } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  EmptyState,
  ErrorNote,
  Field,
  Input,
  Modal,
  PageHeader,
  Pagination,
  Select,
  Spinner,
  Table,
  Td,
  Textarea,
  Th,
} from "@/components/ui";
import { useUrlState } from "@/lib/urlState";

const INVENTORY_KEYS = [["items"], ["item-options"], ["dashboard"]];

function ItemDialog({ item, onClose }: { item: Item | null; onClose: () => void }) {
  const committees = useCommittees();
  const locations = useLocations();
  const [fields, setFields] = useState({
    name: item?.name ?? "",
    owner: item ? String(item.owner) : "",
    location: item ? String(item.location) : "",
    owned_qty: String(item?.owned_qty ?? 1),
    damaged_qty: String(item?.damaged_qty ?? 0),
    remarks: item?.remarks ?? "",
    is_active: item?.is_active ?? true,
  });
  const set = <K extends keyof typeof fields>(key: K, value: (typeof fields)[K]) =>
    setFields({ ...fields, [key]: value });

  const save = useApiMutation(
    () => {
      const body = {
        name: fields.name,
        owner: Number(fields.owner),
        location: Number(fields.location),
        owned_qty: Number(fields.owned_qty),
        damaged_qty: Number(fields.damaged_qty),
        remarks: fields.remarks,
        is_active: fields.is_active,
      };
      return item
        ? call(api.PATCH("/api/v1/items/{id}/", { params: { path: { id: item.id } }, body }))
        : call(api.POST("/api/v1/items/", { body }));
    },
    {
      invalidate: INVENTORY_KEYS,
      toastError: false,
      success: item ? "Item updated." : "Item added.",
      onSuccess: onClose,
    },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);

  return (
    <Modal
      wide
      open
      onOpenChange={(next) => !next && onClose()}
      title={item ? `Edit ${item.name}` : "Add equipment"}
      description={
        item && (item.on_loan > 0 || item.reserved > 0)
          ? `${item.on_loan} out on loan and ${item.reserved} reserved, so the owned count cannot go below what is committed.`
          : undefined
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="item-form" loading={save.isPending}>
            {item ? "Save changes" : "Add item"}
          </Button>
        </>
      }
    >
      <form
        id="item-form"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Name" required error={fieldError("name")}>
          <Input
            value={fields.name}
            onChange={(event) => set("name", event.target.value)}
            required
            maxLength={120}
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Belongs to" required error={fieldError("owner")}>
            <Select value={fields.owner} onChange={(event) => set("owner", event.target.value)} required>
              <option value="">Choose a committee…</option>
              {committees.data
                ?.filter((committee) => committee.is_active || committee.id === item?.owner)
                .map((committee) => (
                  <option key={committee.id} value={committee.id}>
                    {committee.name}
                  </option>
                ))}
            </Select>
          </Field>
          <Field label="Kept in" required error={fieldError("location")}>
            <Select
              value={fields.location}
              onChange={(event) => set("location", event.target.value)}
              required
            >
              <option value="">Choose a location…</option>
              {locations.data
                ?.filter((location) => location.is_active || location.id === item?.location)
                .map((location) => (
                  <option key={location.id} value={location.id}>
                    {location.name}
                  </option>
                ))}
            </Select>
          </Field>
          <Field label="How many we own" required error={fieldError("owned_qty")}>
            <Input
              type="number"
              min={0}
              value={fields.owned_qty}
              onChange={(event) => set("owned_qty", event.target.value)}
              required
            />
          </Field>
          <Field
            label="How many are damaged"
            hint="Damaged items cannot be lent."
            error={fieldError("damaged_qty")}
          >
            <Input
              type="number"
              min={0}
              value={fields.damaged_qty}
              onChange={(event) => set("damaged_qty", event.target.value)}
            />
          </Field>
        </div>
        <Field label="Remarks" error={fieldError("remarks")}>
          <Textarea
            value={fields.remarks}
            onChange={(event) => set("remarks", event.target.value)}
            rows={2}
          />
        </Field>
        {item && (
          <Checkbox
            label="Available to borrow"
            description="Untick to retire an item. It stays on past loans but cannot be requested."
            checked={fields.is_active}
            onChange={(event) => set("is_active", event.target.checked)}
          />
        )}
        <ErrorNote error={save.error} />
      </form>
    </Modal>
  );
}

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
                      {item.name}
                      {!item.is_active && (
                        <span className="ml-2">
                          <Badge tone="neutral">Retired</Badge>
                        </span>
                      )}
                      {item.remarks && (
                        <span className="block text-xs font-normal text-ink-muted">{item.remarks}</span>
                      )}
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
