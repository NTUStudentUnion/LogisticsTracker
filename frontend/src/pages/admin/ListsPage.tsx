import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation, useCommittees, useConditions, useLocations } from "@/api/hooks";
import type { Committee, Condition, Location } from "@/api/types";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  ErrorNote,
  Field,
  Input,
  Modal,
  PageHeader,
  QueryGate,
  Select,
  Table,
  Tabs,
  Td,
  Th,
  Row,
  RowHeading,
  Rows,
} from "@/components/ui";
import { DIVISIONS, divisionLabel } from "@/lib/divisions";
import { useUrlState } from "@/lib/urlState";

const SECTIONS = ["committees", "locations", "conditions"] as const;
type Section = (typeof SECTIONS)[number];

// --- A small generic editor ----------------------------------------------------------------------
/**
 * Every list on this page is "a few named rows you can add, rename and switch off". Rows are never
 * deleted, because past loans and storage entries refer to them; they are switched off instead.
 */
function ListEditor<Item extends { id: number; name: string; is_active?: boolean }>({
  query,
  columns,
  dialog,
  noun,
}: {
  query: { isPending: boolean; isError: boolean; error: unknown; data?: Item[] };
  columns: { head: string; cell: (row: Item) => ReactNode }[];
  dialog: (row: Item | null, close: () => void) => ReactNode;
  noun: string;
}) {
  const [editing, setEditing] = useState<Item | "new" | null>(null);
  const status = (row: Item) =>
    row.is_active === false ? <Badge tone="neutral">Switched off</Badge> : <Badge tone="teal">In use</Badge>;
  return (
    <>
      <div className="mb-3 flex justify-end">
        <Button onClick={() => setEditing("new")}>Add {noun}</Button>
      </div>
      <QueryGate query={query}>
        <Card padded={false}>
          <Rows>
            {query.data?.map((row) => (
              <Row key={row.id}>
                <RowHeading title={row.name} aside={status(row)} />
                {columns.map((column) => {
                  const value = column.cell(row);
                  return value === "–" ? null : (
                    <p key={column.head} className="text-sm">
                      <span className="text-ink-muted">{column.head}: </span>
                      {value}
                    </p>
                  );
                })}
                <Button
                  variant="ghost"
                  size="sm"
                  className="mt-1 -ml-3"
                  aria-label={`Edit ${row.name}`}
                  onClick={() => setEditing(row)}
                >
                  Edit
                </Button>
              </Row>
            ))}
          </Rows>
          <Table from="md">
            <thead>
              <tr>
                <Th>Name</Th>
                {columns.map((column) => (
                  <Th key={column.head}>{column.head}</Th>
                ))}
                <Th>Status</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {query.data?.map((row) => (
                <tr key={row.id} className="hover:bg-surface-hover">
                  <Td className="font-medium">{row.name}</Td>
                  {columns.map((column) => (
                    <Td key={column.head}>{column.cell(row)}</Td>
                  ))}
                  <Td>{status(row)}</Td>
                  <Td align="right">
                    <Button variant="ghost" size="sm" onClick={() => setEditing(row)}>
                      Edit
                    </Button>
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Card>
      </QueryGate>
      {editing && dialog(editing === "new" ? null : editing, () => setEditing(null))}
    </>
  );
}

function FormDialog({
  title,
  onClose,
  onSubmit,
  loading,
  error,
  initialFocus,
  children,
}: {
  title: string;
  onClose: () => void;
  onSubmit: () => void;
  loading: boolean;
  error: unknown;
  /** The field that has focus as the dialog opens (never `autoFocus`: see frontend/AGENTS.md). */
  initialFocus: { current: HTMLElement | null };
  children: ReactNode;
}) {
  return (
    <Modal
      open
      onOpenChange={(next) => !next && onClose()}
      title={title}
      initialFocus={initialFocus}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="list-form" loading={loading}>
            Save
          </Button>
        </>
      }
    >
      <form
        id="list-form"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        {children}
        <ErrorNote error={error} />
      </form>
    </Modal>
  );
}

const fieldError = (error: unknown, field: string) =>
  error instanceof ApiError ? error.fields[field] : undefined;

// --- Committees ----------------------------------------------------------------------------------
function CommitteeDialog({ row, close }: { row: Committee | null; close: () => void }) {
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(row?.name ?? "");
  const [fullName, setFullName] = useState(row?.full_name ?? "");
  const [division, setDivision] = useState<string>(row?.division ?? "");
  const [isOperations, setIsOperations] = useState(row?.is_operations ?? false);
  const [isDefaultOwner, setIsDefaultOwner] = useState(row?.is_default_owner ?? false);
  const [isActive, setIsActive] = useState(row?.is_active ?? true);
  const save = useApiMutation(
    () => {
      const body = {
        name,
        full_name: fullName,
        division: division as Committee["division"],
        is_operations: isOperations,
        is_default_owner: isDefaultOwner,
        is_active: isActive,
      };
      return row
        ? call(api.PATCH("/api/v1/committees/{id}/", { params: { path: { id: row.id } }, body }))
        : call(api.POST("/api/v1/committees/", { body }));
    },
    { invalidate: [["committees"], ["me"]], toastError: false, success: "Saved.", onSuccess: close },
  );
  return (
    <FormDialog
      title={row ? `Edit ${row.name}` : "Add committee"}
      onClose={close}
      onSubmit={() => save.mutate()}
      loading={save.isPending}
      error={save.error}
      initialFocus={nameRef}
    >
      <Field
        label="Short name"
        required
        hint="As it is used on the floor, for example WIC."
        error={fieldError(save.error, "name")}
      >
        <Input ref={nameRef} value={name} onChange={(event) => setName(event.target.value)} required />
      </Field>
      <Field
        label="Full name"
        hint="For example Wellbeing Initiatives Committee. Pickers show this first, and the short name beside it."
        error={fieldError(save.error, "full_name")}
      >
        <Input value={fullName} onChange={(event) => setFullName(event.target.value)} maxLength={120} />
      </Field>
      <Field
        label="Division"
        hint="Groups the committee in pickers, as on the union's website. Leave it empty for the union as a whole."
        error={fieldError(save.error, "division")}
      >
        <Select value={division} onChange={(event) => setDivision(event.target.value)}>
          <option value="">No division</option>
          {DIVISIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </Field>
      <Checkbox
        label="Runs the store room"
        description="Marks the Operations Support Committee. Informational."
        checked={isOperations}
        onChange={(event) => setIsOperations(event.target.checked)}
      />
      <Checkbox
        label="Default owner of equipment"
        description="Pre-selected as the owner when adding union-owned equipment."
        checked={isDefaultOwner}
        onChange={(event) => setIsDefaultOwner(event.target.checked)}
      />
      {row && (
        <Checkbox
          label="In use"
          description="Switch off a committee that no longer exists. Past loans keep its name."
          checked={isActive}
          onChange={(event) => setIsActive(event.target.checked)}
        />
      )}
    </FormDialog>
  );
}

// --- Locations -----------------------------------------------------------------------------------
function LocationDialog({ row, close }: { row: Location | null; close: () => void }) {
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(row?.name ?? "");
  const [isActive, setIsActive] = useState(row?.is_active ?? true);
  const save = useApiMutation(
    () => {
      const body = { name, is_active: isActive };
      return row
        ? call(api.PATCH("/api/v1/locations/{id}/", { params: { path: { id: row.id } }, body }))
        : call(api.POST("/api/v1/locations/", { body }));
    },
    { invalidate: [["locations"]], toastError: false, success: "Saved.", onSuccess: close },
  );
  return (
    <FormDialog
      title={row ? `Edit ${row.name}` : "Add location"}
      onClose={close}
      onSubmit={() => save.mutate()}
      loading={save.isPending}
      error={save.error}
      initialFocus={nameRef}
    >
      <Field label="Name" required error={fieldError(save.error, "name")}>
        <Input ref={nameRef} value={name} onChange={(event) => setName(event.target.value)} required />
      </Field>
      {row && (
        <Checkbox
          label="In use"
          description="Switch off a place nothing is kept in any more."
          checked={isActive}
          onChange={(event) => setIsActive(event.target.checked)}
        />
      )}
    </FormDialog>
  );
}

// --- Conditions ----------------------------------------------------------------------------------
const STOCK_EFFECTS = [
  { value: "none", label: "Back in the room as normal" },
  { value: "damaged", label: "Counted as damaged stock" },
  { value: "lost", label: "Written off from what we own" },
] as const;

function ConditionDialog({ row, close }: { row: Condition | null; close: () => void }) {
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(row?.name ?? "");
  const [effect, setEffect] = useState<string>(row?.stock_effect ?? "none");
  const [order, setOrder] = useState(String(row?.sort_order ?? 0));
  const [isActive, setIsActive] = useState(row?.is_active ?? true);
  const save = useApiMutation(
    () => {
      const body = {
        name,
        stock_effect: effect as Condition["stock_effect"],
        sort_order: Number(order),
        is_active: isActive,
      };
      return row
        ? call(api.PATCH("/api/v1/conditions/{id}/", { params: { path: { id: row.id } }, body }))
        : call(api.POST("/api/v1/conditions/", { body }));
    },
    { invalidate: [["conditions"]], toastError: false, success: "Saved.", onSuccess: close },
  );
  return (
    <FormDialog
      title={row ? `Edit ${row.name}` : "Add condition"}
      onClose={close}
      onSubmit={() => save.mutate()}
      loading={save.isPending}
      error={save.error}
      initialFocus={nameRef}
    >
      <Field
        label="Name"
        required
        hint="For example Good, Damaged, Lost."
        error={fieldError(save.error, "name")}
      >
        <Input ref={nameRef} value={name} onChange={(event) => setName(event.target.value)} required />
      </Field>
      <Field label="What it does to stock" error={fieldError(save.error, "stock_effect")}>
        <Select value={effect} onChange={(event) => setEffect(event.target.value)}>
          {STOCK_EFFECTS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label="Order in the list"
        hint="Lower numbers come first."
        error={fieldError(save.error, "sort_order")}
      >
        <Input type="number" value={order} onChange={(event) => setOrder(event.target.value)} />
      </Field>
      {row && (
        <Checkbox label="In use" checked={isActive} onChange={(event) => setIsActive(event.target.checked)} />
      )}
    </FormDialog>
  );
}

// --- Page ----------------------------------------------------------------------------------------
export function ListsPage() {
  const [state, set] = useUrlState({ section: "committees" });
  const section: Section = (SECTIONS as readonly string[]).includes(state.section)
    ? (state.section as Section)
    : "committees";
  const committees = useCommittees();
  const locations = useLocations();
  const conditions = useConditions();

  return (
    <>
      <PageHeader title="Lists" subtitle="The choices that appear in drop-downs across the system." />
      <Tabs
        label="Lists"
        value={section}
        onChange={(value) => set({ section: value })}
        tabs={[
          { value: "committees", label: "Committees" },
          { value: "locations", label: "Locations" },
          { value: "conditions", label: "Return conditions" },
        ]}
      />
      {section === "committees" && (
        <ListEditor
          noun="committee"
          query={committees}
          columns={[
            { head: "Full name", cell: (row: Committee) => row.full_name || "–" },
            {
              head: "Division",
              cell: (row: Committee) => (row.division ? divisionLabel(row.division) : "–"),
            },
            {
              head: "Notes",
              cell: (row: Committee) =>
                [row.is_operations && "Runs the store room", row.is_default_owner && "Default owner"]
                  .filter(Boolean)
                  .join(" · ") || "–",
            },
          ]}
          dialog={(row, close) => <CommitteeDialog row={row} close={close} />}
        />
      )}
      {section === "locations" && (
        <ListEditor
          noun="location"
          query={locations}
          columns={[]}
          dialog={(row, close) => <LocationDialog row={row} close={close} />}
        />
      )}
      {section === "conditions" && (
        <ListEditor
          noun="condition"
          query={conditions}
          columns={[
            {
              head: "Effect on stock",
              cell: (row: Condition) =>
                STOCK_EFFECTS.find((option) => option.value === row.stock_effect)?.label ?? "–",
            },
            { head: "Order", cell: (row: Condition) => row.sort_order ?? 0 },
          ]}
          dialog={(row, close) => <ConditionDialog row={row} close={close} />}
        />
      )}
    </>
  );
}
