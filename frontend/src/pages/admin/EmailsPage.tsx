import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import { PAGE_SIZE, type EmailMessage } from "@/api/types";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Input,
  PageHeader,
  Pagination,
  Spinner,
  Table,
  Tabs,
  Td,
  Th,
} from "@/components/ui";
import { formatDateTime } from "@/lib/format";
import { useUrlState } from "@/lib/urlState";

const TABS = ["all", "pending", "failed", "sent", "cancelled"] as const;
type Tab = (typeof TABS)[number];
const TAB_LABELS: Record<Tab, string> = {
  all: "All",
  pending: "Waiting to send",
  failed: "Failed",
  sent: "Sent",
  cancelled: "Cancelled",
};
const STATUS_TONE = { pending: "yellow", sent: "teal", failed: "red", cancelled: "neutral" } as const;
const EMAIL_KEYS = [["emails"]];

export function EmailsPage() {
  const [state, set, page] = useUrlState({ status: "all", q: "" });
  const status: Tab = (TABS as readonly string[]).includes(state.status) ? (state.status as Tab) : "all";

  const emails = useQuery({
    queryKey: ["emails", status, state.q, page],
    queryFn: () =>
      call(
        api.GET("/api/v1/emails/", {
          params: {
            query: { status: status === "all" ? undefined : status, search: state.q || undefined, page },
          },
        }),
      ),
    placeholderData: keepPreviousData,
    // Delivery happens in the background, so keep an eye on it.
    refetchInterval: 15_000,
  });

  const retry = useApiMutation(
    (email: EmailMessage) =>
      call(api.POST("/api/v1/emails/{id}/retry/", { params: { path: { id: email.id } } })),
    { invalidate: EMAIL_KEYS, success: "Queued to send again." },
  );
  const cancel = useApiMutation(
    (email: EmailMessage) =>
      call(api.POST("/api/v1/emails/{id}/cancel/", { params: { path: { id: email.id } } })),
    { invalidate: EMAIL_KEYS, success: "Email cancelled." },
  );

  return (
    <>
      <PageHeader
        title="Email outbox"
        subtitle="Every email the system has sent or is about to send. Failed emails are retried automatically."
      />
      <Tabs
        label="Email status"
        value={status}
        onChange={(value) => set({ status: value })}
        tabs={TABS.map((value) => ({ value, label: TAB_LABELS[value] }))}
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
              aria-label="Search emails"
              placeholder="Search by recipient or subject"
              className="pl-9"
              value={state.q}
              onChange={(event) => set({ q: event.target.value })}
            />
          </div>
        </div>
        {emails.isPending && <Spinner />}
        {emails.isError && (
          <div className="p-4">
            <ErrorNote error={emails.error} />
          </div>
        )}
        {emails.data && emails.data.results.length === 0 && <EmptyState title="No emails here" />}
        {emails.data && emails.data.results.length > 0 && (
          <>
            <Table>
              <thead>
                <tr>
                  <Th>Created</Th>
                  <Th>To</Th>
                  <Th>Subject</Th>
                  <Th>Status</Th>
                  <Th />
                </tr>
              </thead>
              <tbody>
                {emails.data.results.map((email) => (
                  <tr key={email.id} className="align-top hover:bg-surface-hover">
                    <Td className="whitespace-nowrap">{formatDateTime(email.created_at)}</Td>
                    <Td>
                      {email.to_name || email.to_email}
                      {email.to_name && (
                        <span className="block text-[13px] text-ink-muted">{email.to_email}</span>
                      )}
                    </Td>
                    <Td className="max-w-80">
                      {email.subject}
                      <span className="block text-xs text-ink-muted">{email.event}</span>
                      {email.status === "failed" && email.last_error && (
                        <span className="mt-1 block text-xs break-words text-danger">{email.last_error}</span>
                      )}
                    </Td>
                    <Td>
                      <Badge tone={STATUS_TONE[email.status]}>{TAB_LABELS[email.status]}</Badge>
                      {email.status === "pending" && email.attempts > 0 && (
                        <span className="mt-1 block text-xs text-ink-muted">
                          Attempt {email.attempts + 1}
                        </span>
                      )}
                      {email.status === "sent" && email.sent_at && (
                        <span className="mt-1 block text-xs text-ink-muted">
                          {formatDateTime(email.sent_at)}
                        </span>
                      )}
                    </Td>
                    <Td align="right" className="whitespace-nowrap">
                      {(email.status === "failed" || email.status === "cancelled") && (
                        <Button variant="ghost" size="sm" onClick={() => retry.mutate(email)}>
                          Send again
                        </Button>
                      )}
                      {(email.status === "pending" || email.status === "failed") && (
                        <Button variant="ghost" size="sm" onClick={() => cancel.mutate(email)}>
                          Cancel
                        </Button>
                      )}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination
              page={page}
              count={emails.data.count}
              pageSize={PAGE_SIZE}
              onPage={(next) => set({ page: String(next) })}
            />
          </>
        )}
      </Card>
    </>
  );
}
