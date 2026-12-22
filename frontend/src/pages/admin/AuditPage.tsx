import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { api, call } from "@/api/client";
import { PAGE_SIZE } from "@/api/types";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Input,
  SearchInput,
  PageHeader,
  Pagination,
  Row,
  Rows,
  ListSkeleton,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { parseVia } from "@/lib/audit";
import { formatDateTime } from "@/lib/format";
import { useUrlState } from "@/lib/urlState";

const ENTITY_TYPES = [
  ["loan", "Loans"],
  ["storage", "Storage"],
  ["item", "Inventory"],
  ["user", "Users"],
  ["role", "Roles"],
  ["committee", "Committees"],
  ["location", "Locations"],
  ["condition", "Conditions"],
  ["settings", "Settings"],
  ["accesstoken", "Access keys"],
] as const;

/** "from → to" for each changed field, so a row can be expanded to show exactly what changed. */
function ChangeList({ changes }: { changes: unknown }) {
  if (!changes || typeof changes !== "object" || Object.keys(changes).length === 0) {
    return <p className="text-sm text-ink-muted">No field-level details were recorded.</p>;
  }
  const show = (value: unknown) =>
    value === null || value === undefined || value === ""
      ? "(empty)"
      : typeof value === "object"
        ? JSON.stringify(value)
        : String(value);
  return (
    <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[10rem_1fr]">
      {Object.entries(changes as Record<string, unknown>).map(([field, change]) => {
        const pair = Array.isArray(change) && change.length === 2 ? change : null;
        return (
          <Fragment key={field}>
            <dt className="font-medium text-ink-muted">{field.replaceAll("_", " ")}</dt>
            <dd>{pair ? `${show(pair[0])} → ${show(pair[1])}` : show(change)}</dd>
          </Fragment>
        );
      })}
    </dl>
  );
}

/**
 * "via MCP" and the key's name, under the person's name, when their AI assistant did the work for them.
 * Nothing at all when they acted directly. The name is text a person typed, so it wraps and is never
 * treated as markup.
 */
function ViaMarker({ via }: { via: string }) {
  const parsed = parseVia(via);
  if (!parsed) return null;
  return (
    <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5">
      <Badge tone="sky">via {parsed.channel}</Badge>
      {parsed.name && <span className="text-xs break-words text-ink-muted">{parsed.name}</span>}
    </span>
  );
}

export function AuditPage() {
  const [state, set, page] = useUrlState({ q: "", entity: "", after: "", before: "" });
  const [open, setOpen] = useState<number | null>(null);

  const entries = useQuery({
    queryKey: ["audit", state.q, state.entity, state.after, state.before, page],
    queryFn: () =>
      call(
        api.GET("/api/v1/audit/", {
          params: {
            query: {
              search: state.q || undefined,
              entity_type: state.entity || undefined,
              after: state.after || undefined,
              before: state.before || undefined,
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
        title="Audit log"
        subtitle="Who changed what, and when. Entries cannot be edited or removed."
      />
      <Card padded={false}>
        <div className="flex flex-wrap items-end gap-3 border-b border-line p-4">
          <SearchInput
            label="Search the audit log"
            placeholder="Person, key or what happened"
            value={state.q}
            onChange={(event) => set({ q: event.target.value })}
          />
          <Select
            aria-label="Kind"
            className="w-44"
            value={state.entity}
            onChange={(event) => set({ entity: event.target.value })}
          >
            <option value="">Everything</option>
            {ENTITY_TYPES.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
          <label className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
            From
            <Input
              type="date"
              className="w-40 max-w-full"
              value={state.after}
              onChange={(event) => set({ after: event.target.value })}
            />
          </label>
          <label className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
            To
            <Input
              type="date"
              className="w-40 max-w-full"
              value={state.before}
              onChange={(event) => set({ before: event.target.value })}
            />
          </label>
        </div>

        {entries.isPending && <ListSkeleton />}
        {entries.isError && (
          <div className="p-4">
            <ErrorNote error={entries.error} />
          </div>
        )}
        {entries.data && entries.data.results.length === 0 && (
          <EmptyState title="Nothing recorded for those filters" />
        )}
        {entries.data && entries.data.results.length > 0 && (
          <>
            <Rows from="lg">
              {entries.data.results.map((entry) => (
                <Row key={entry.id}>
                  <p className="font-medium">{entry.summary}</p>
                  <p className="text-sm text-ink-muted">
                    {entry.actor_label || "System"}, {formatDateTime(entry.created_at)}
                  </p>
                  <p className="text-xs break-all text-ink-muted">{entry.action}</p>
                  <ViaMarker via={entry.via} />
                  <Button
                    variant="ghost"
                    size="sm"
                    className="mt-1 -ml-3"
                    aria-expanded={open === entry.id}
                    onClick={() => setOpen(open === entry.id ? null : entry.id)}
                  >
                    {open === entry.id ? "Hide details" : "Details"}
                  </Button>
                  {open === entry.id && (
                    <div className="mt-2 rounded-lg bg-surface-sunken p-3">
                      <ChangeList changes={entry.changes} />
                    </div>
                  )}
                </Row>
              ))}
            </Rows>
            <Table from="lg">
              <thead>
                <tr>
                  <Th>When</Th>
                  <Th>Who</Th>
                  <Th>What happened</Th>
                  <Th />
                </tr>
              </thead>
              <tbody>
                {entries.data.results.map((entry) => (
                  <Fragment key={entry.id}>
                    <tr className="hover:bg-surface-hover">
                      <Td className="whitespace-nowrap">{formatDateTime(entry.created_at)}</Td>
                      <Td>
                        {entry.actor_label || "System"}
                        <ViaMarker via={entry.via} />
                      </Td>
                      <Td>
                        {entry.summary}
                        <span className="block text-xs text-ink-muted">{entry.action}</span>
                      </Td>
                      <Td align="right">
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-expanded={open === entry.id}
                          onClick={() => setOpen(open === entry.id ? null : entry.id)}
                        >
                          {open === entry.id ? "Hide" : "Details"}
                        </Button>
                      </Td>
                    </tr>
                    {open === entry.id && (
                      <tr className="bg-surface-sunken">
                        <Td className="px-5 py-3" colSpan={4}>
                          <ChangeList changes={entry.changes} />
                        </Td>
                      </tr>
                    )}
                  </Fragment>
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
