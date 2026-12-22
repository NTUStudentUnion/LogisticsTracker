import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CornerDownLeft, FileText, LoaderCircle, Search, X } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, call } from "@/api/client";
import type { LoanStatus, StorageStatus } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ItemThumb } from "@/components/ItemThumb";
import { LoanStatusBadge, StorageStatusBadge } from "@/components/StatusBadge";
import { cn, overlayClass } from "@/components/ui";
import { formatDate } from "@/lib/format";
import {
  RESULTS_PER_GROUP,
  buildSections,
  flattenSections,
  isSearchShortcut,
  isSearchable,
  matchPages,
  moveHighlight,
  normaliseQuery,
  searchAnnouncement,
  searchableSources,
  visiblePages,
  type RecordSource,
  type SearchResult,
} from "@/lib/masterSearch";
import { SEARCH_PAGES } from "./navigation";

/** How long typing must pause before the server is asked, so each key press is not a request. */
const DEBOUNCE_MS = 200;
/** Pages offered before anything is typed. */
const STARTING_PAGES = 8;

function useDebounced(value: string, delay: number) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

interface Found {
  results: SearchResult[];
  count: number;
}

/** A row's picture or badge, kept beside the plain result so the pure code never sees React. */
type Extras = Map<string, { lead?: ReactNode; aside?: ReactNode }>;

/**
 * Asks each list the person may see for the first few matches, in parallel. Each list is scoped by the
 * server exactly as its own page is, so a member only finds their committees' loans.
 */
function useRecordSearch(query: string, sources: RecordSource[]) {
  const enabled = (source: RecordSource) => isSearchable(query) && sources.includes(source);
  const common = { staleTime: 30_000, retry: false } as const;
  const search = { search: query, page_size: RESULTS_PER_GROUP };

  const items = useQuery({
    ...common,
    queryKey: ["search", "items", query],
    queryFn: () => call(api.GET("/api/v1/items/", { params: { query: search } })),
    enabled: enabled("items"),
  });
  const loans = useQuery({
    ...common,
    queryKey: ["search", "loans", query],
    queryFn: () => call(api.GET("/api/v1/loans/", { params: { query: search } })),
    enabled: enabled("loans"),
  });
  const storage = useQuery({
    ...common,
    queryKey: ["search", "storage", query],
    queryFn: () => call(api.GET("/api/v1/storage/entries/", { params: { query: search } })),
    enabled: enabled("storage"),
  });
  const people = useQuery({
    ...common,
    queryKey: ["search", "people", query],
    queryFn: () => call(api.GET("/api/v1/users/", { params: { query: search } })),
    enabled: enabled("people"),
  });

  return useMemo(() => {
    const extras: Extras = new Map();
    const records: Partial<Record<RecordSource, Found>> = {};
    if (items.data) {
      records.items = {
        count: items.data.count,
        results: items.data.results.map((item) => {
          const id = `items-${item.id}`;
          extras.set(id, {
            lead: <ItemThumb src={item.cover} name="" size="sm" />,
            aside: <span className="text-sm text-ink-muted">{item.available} available</span>,
          });
          return {
            id,
            group: "items",
            to: `/inventory/${item.id}`,
            label: item.name,
            detail: `${item.is_active === false ? "Retired · " : ""}${item.owner_name} · ${item.location_name}`,
          };
        }),
      };
    }
    if (loans.data) {
      records.loans = {
        count: loans.data.count,
        results: loans.data.results.map((loan) => {
          const id = `loans-${loan.id}`;
          extras.set(id, {
            aside: <LoanStatusBadge status={loan.status as LoanStatus} overdue={loan.is_overdue} />,
          });
          return {
            id,
            group: "loans",
            to: `/loans/${loan.id}`,
            label: `${loan.reference} · ${loan.committee_name}`,
            detail: loan.purpose
              ? `${loan.purpose} · due back ${formatDate(loan.due_date)}`
              : `Due back ${formatDate(loan.due_date)}`,
          };
        }),
      };
    }
    if (storage.data) {
      records.storage = {
        count: storage.data.count,
        results: storage.data.results.map((entry) => {
          const id = `storage-${entry.id}`;
          extras.set(id, { aside: <StorageStatusBadge status={entry.status as StorageStatus} /> });
          return {
            id,
            group: "storage",
            to: `/storage/requests/${entry.id}`,
            label: `${entry.reference} · ${entry.committee_name}`,
            detail: `${entry.direction === "put_in" ? "Put in" : "Take out"} ${entry.qty} × ${entry.name}`,
          };
        }),
      };
    }
    if (people.data) {
      records.people = {
        count: people.data.count,
        results: people.data.results.map((person) => ({
          id: `people-${person.id}`,
          group: "people",
          to: `/admin/users?q=${encodeURIComponent(person.email)}`,
          label: person.display_name,
          detail: `${person.email} · ${person.role_name}`,
        })),
      };
    }
    const all = [items, loans, storage, people];
    return {
      records,
      extras,
      loading: all.some((q) => q.isFetching),
      failed: all.some((q) => q.isError),
    };
  }, [items, loans, storage, people]);
}

function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="rounded border border-line bg-surface-sunken px-1.5 py-0.5 font-sans text-xs font-medium text-ink-muted">
      {children}
    </kbd>
  );
}

/**
 * The master search in the header: one place to find a page, a piece of equipment, a loan, a storage
 * request or a person. It opens from the search field in the header, from "/" outside a field (as in Google
 * Cloud's console) and from Ctrl+K or Command+K. Focus stays in the search box and the arrow keys move a
 * highlight through the results (`aria-activedescendant`), as in the pickers; Enter opens the highlighted one.
 */
export function MasterSearch() {
  const { canAny } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  const query = normaliseQuery(useDebounced(text, DEBOUNCE_MS));
  const pages = useMemo(() => visiblePages(SEARCH_PAGES, canAny), [canAny]);
  const sources = useMemo(() => searchableSources(canAny), [canAny]);
  const { records, extras, loading, failed } = useRecordSearch(query, sources);

  const typed = normaliseQuery(text);
  const sections = useMemo(() => {
    if (!typed) return buildSections(pages.slice(0, STARTING_PAGES), {}, "");
    return buildSections(matchPages(pages, typed), isSearchable(query) ? records : {}, query);
  }, [typed, pages, query, records]);
  const rows = useMemo(() => flattenSections(sections), [sections]);
  // The searches still running for what is typed now (the debounce counts as running).
  const settling = isSearchable(typed) && sources.length > 0 && (loading || typed !== query);

  // Keep a row highlighted while there are rows: the first, unless the highlighted one is still shown.
  useEffect(() => {
    setActive((current) =>
      current && rows.some((row) => row.id === current) ? current : (rows[0]?.id ?? null),
    );
  }, [rows]);

  // Keep the highlighted row in view as the arrow keys move it.
  useEffect(() => {
    if (!active) return;
    document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [active, listId]);

  // "/" and Ctrl+K / Command+K open the search from anywhere in the app.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      const { key, ctrlKey, metaKey, altKey } = event;
      if (!isSearchShortcut({ key, ctrlKey, metaKey, altKey, target: event.target as HTMLElement | null }))
        return;
      event.preventDefault();
      setOpen(true);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const go = (row: SearchResult | undefined) => {
    if (!row) return;
    setOpen(false);
    navigate(row.to);
  };

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    if (!next) setText("");
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    const moves: Record<string, "next" | "prev"> = { ArrowDown: "next", ArrowUp: "prev" };
    if (moves[event.key]) {
      event.preventDefault();
      setActive((current) => moveHighlight(rows, current, moves[event.key]));
    } else if (event.key === "Enter") {
      event.preventDefault();
      go(rows.find((row) => row.id === active));
    }
  };

  const announcement = typed ? searchAnnouncement(rows.length, typed, settling) : "";

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {/* The field in the header. From `md` it looks like the search box it opens; narrower, an icon. */}
      <Dialog.Trigger
        className={cn(
          "group flex items-center gap-3 rounded-lg text-sidebar-ink-muted focus-visible:outline-sidebar-ink",
          "p-2 hover:bg-sidebar-active hover:text-sidebar-ink md:w-full md:max-w-2xl md:border md:border-sidebar-line md:bg-sidebar-hover md:px-3",
        )}
      >
        <Search className="size-5 shrink-0" aria-hidden />
        <span className="sr-only md:not-sr-only md:flex-1 md:truncate md:text-left">
          Search equipment, loans, storage, people and pages
        </span>
        <span aria-hidden className="hidden items-center gap-1 text-xs md:flex">
          <span className="rounded border border-sidebar-line px-1.5 py-0.5 font-medium">/</span>
        </span>
      </Dialog.Trigger>

      <Dialog.Portal>
        <Dialog.Overlay className={overlayClass} />
        <Dialog.Content
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            inputRef.current?.focus();
          }}
          className={cn(
            "fixed top-2 left-1/2 z-50 flex max-h-[calc(100dvh-1rem)] w-[calc(100vw-1rem)] max-w-2xl -translate-x-1/2 flex-col",
            "overflow-hidden rounded-card border border-line bg-surface-raised text-ink shadow-xl sm:top-3",
            "data-[state=closed]:animate-dialog-out data-[state=open]:animate-dialog-in",
          )}
        >
          <Dialog.Title className="sr-only">Search</Dialog.Title>
          <div className="flex items-center gap-2 border-b border-line px-4 py-1.5">
            <Search className="size-5 shrink-0 text-ink-muted" aria-hidden />
            <input
              ref={inputRef}
              type="text"
              enterKeyHint="go"
              role="combobox"
              aria-label="Search equipment, loans, storage, people and pages"
              aria-expanded={rows.length > 0}
              aria-controls={listId}
              aria-autocomplete="list"
              aria-activedescendant={active ? `${listId}-${active}` : undefined}
              autoComplete="off"
              spellCheck={false}
              placeholder="Search equipment, loans, storage, people and pages"
              value={text}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={onKeyDown}
              className="h-11 min-w-0 flex-1 rounded-lg bg-transparent px-2 text-base text-ink placeholder:text-ink-subtle focus-visible:-outline-offset-2"
            />
            {settling && <LoaderCircle className="size-5 shrink-0 animate-spin text-ink-muted" aria-hidden />}
            <Dialog.Close
              aria-label="Close search"
              className="rounded-lg p-1 text-ink-muted hover:bg-surface-hover hover:text-brand"
            >
              <X className="size-5" aria-hidden />
            </Dialog.Close>
          </div>

          <div
            ref={listRef}
            id={listId}
            role="listbox"
            aria-label="Results"
            className="flex-1 overflow-y-auto py-2"
          >
            {sections.map((section) => (
              <div
                key={section.key}
                role="group"
                aria-labelledby={`${listId}-${section.key}`}
                className="pb-1"
              >
                <p
                  id={`${listId}-${section.key}`}
                  className="px-4 pt-2 pb-1 text-xs font-semibold text-ink-muted"
                >
                  {typed ? section.title : "Go to"}
                </p>
                {[...section.results, ...(section.seeAll ? [section.seeAll] : [])].map((row) => {
                  const extra = extras.get(row.id);
                  const isSeeAll = row === section.seeAll;
                  const highlighted = row.id === active;
                  return (
                    <div
                      key={row.id}
                      id={`${listId}-${row.id}`}
                      role="option"
                      aria-selected={highlighted}
                      onMouseDown={(event) => event.preventDefault()} // keep focus in the search box
                      onMouseMove={() => setActive(row.id)}
                      onClick={() => go(row)}
                      className={cn(
                        "mx-2 flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2",
                        highlighted && "bg-surface-hover",
                      )}
                    >
                      {extra?.lead ??
                        (isSeeAll ? (
                          <ArrowRight className="size-4 shrink-0 text-brand" aria-hidden />
                        ) : row.group === "pages" ? (
                          <FileText className="size-4 shrink-0 text-ink-muted" aria-hidden />
                        ) : null)}
                      <span className="min-w-0 flex-1">
                        <span className={cn("block truncate font-medium", isSeeAll && "text-brand")}>
                          {row.label}
                        </span>
                        {row.detail && (
                          <span className="block truncate text-sm text-ink-muted">{row.detail}</span>
                        )}
                      </span>
                      {extra?.aside && <span className="hidden shrink-0 sm:block">{extra.aside}</span>}
                      {highlighted && (
                        <CornerDownLeft
                          className="hidden size-4 shrink-0 text-ink-muted sm:block"
                          aria-hidden
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            ))}

            {typed && rows.length === 0 && !settling && (
              <p className="px-4 py-6 text-center text-ink-muted">
                {isSearchable(typed) ? `Nothing matches “${typed}”.` : "Type at least 2 letters to search."}
              </p>
            )}
            {failed && (
              <p className="px-4 py-2 text-sm text-danger">Some results could not be loaded. Try again.</p>
            )}
          </div>

          <div className="hidden items-center gap-4 border-t border-line bg-surface-sunken px-4 py-2 text-xs text-ink-muted sm:flex">
            <span className="flex items-center gap-1">
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd> to move
            </span>
            <span className="flex items-center gap-1">
              <Kbd>Enter</Kbd> to open
            </span>
            <span className="flex items-center gap-1">
              <Kbd>Esc</Kbd> to close
            </span>
          </div>

          <p className="sr-only" aria-live="polite">
            {announcement}
          </p>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
