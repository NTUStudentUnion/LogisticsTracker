import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, call } from "@/api/client";
import { LOAN_KEYS, useApiMutation, useCommittees, useItemOptions } from "@/api/hooks";
import type { LoanCreate } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import {
  Button,
  Card,
  Checkbox,
  ErrorNote,
  Field,
  Input,
  PageHeader,
  QueryGate,
  Select,
  Textarea,
} from "@/components/ui";
import { addDays, todayISO } from "@/lib/format";
import { LinesEditor, newLine, toLines, type LineDraft } from "./LinesEditor";

export function LoanFormPage() {
  const { user, can } = useAuth();
  const navigate = useNavigate();
  const isManager = can("loans.manage");
  const committees = useCommittees();
  const items = useItemOptions();
  const settings = useQuery({
    queryKey: ["settings-public"],
    queryFn: () => call(api.GET("/api/v1/settings/public/")),
    staleTime: 5 * 60 * 1000,
  });
  const defaultDays = settings.data?.loan_default_days ?? 7;

  const own = user?.committees ?? [];
  const options = isManager ? (committees.data ?? []).filter((committee) => committee.is_active) : own;

  const [committee, setCommittee] = useState(own.length === 1 ? String(own[0]!.id) : "");
  const [contactName, setContactName] = useState(user?.display_name ?? "");
  const [contactEmail, setContactEmail] = useState(user?.email ?? "");
  const [contactPhone, setContactPhone] = useState("");
  const [purpose, setPurpose] = useState("");
  const [remarks, setRemarks] = useState("");
  const [issueNow, setIssueNow] = useState(false);
  const [collect, setCollect] = useState(addDays(todayISO(), 1));
  const [due, setDue] = useState<string | null>(null); // null until edited: follows the collect date
  const [lines, setLines] = useState<LineDraft[]>([newLine()]);

  const effectiveDue = due ?? addDays(collect, defaultDays);

  const create = useApiMutation((body: LoanCreate) => call(api.POST("/api/v1/loans/", { body })), {
    invalidate: LOAN_KEYS,
    toastError: false,
    success: "Loan saved.",
    onSuccess: (loan) => navigate(`/loans/${loan.id}`),
  });

  const fieldError = (name: string) =>
    create.error instanceof ApiError ? create.error.fields[name] : undefined;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate({
      committee: Number(committee),
      contact_name: contactName,
      contact_email: contactEmail,
      contact_phone: contactPhone,
      purpose,
      remarks,
      needed_from: collect,
      due_date: effectiveDue,
      lines: toLines(lines),
      issue_now: issueNow,
      date_out: issueNow ? collect : null,
    });
  };

  return (
    <>
      <PageHeader
        title={issueNow ? "Record a loan" : "New loan request"}
        subtitle={
          issueNow
            ? "Record equipment that has already been handed over."
            : "The Operations Support Committee will review your request and email you its decision."
        }
      />
      <QueryGate query={items}>
        <form onSubmit={submit} className="max-w-3xl space-y-6">
          <Card className="space-y-4">
            <h2 className="section-title">Who is borrowing</h2>
            {options.length === 0 && !committees.isPending ? (
              <ErrorNote error="You are not part of any committee yet, so you cannot request a loan. Ask the Operations Support Committee to add you." />
            ) : (
              <Field label="Committee" required error={fieldError("committee")}>
                <Select value={committee} onChange={(event) => setCommittee(event.target.value)} required>
                  <option value="">Choose a committee…</option>
                  {options.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.name}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Contact person" required error={fieldError("contact_name")}>
                <Input
                  value={contactName}
                  onChange={(event) => setContactName(event.target.value)}
                  required
                />
              </Field>
              <Field
                label="Contact email"
                hint="Reminders and updates are also sent here."
                error={fieldError("contact_email")}
              >
                <Input
                  type="email"
                  value={contactEmail}
                  onChange={(event) => setContactEmail(event.target.value)}
                />
              </Field>
              <Field label="Contact phone" error={fieldError("contact_phone")}>
                <Input
                  type="tel"
                  value={contactPhone}
                  onChange={(event) => setContactPhone(event.target.value)}
                />
              </Field>
            </div>
          </Card>

          <Card className="space-y-4">
            <h2 className="section-title">What and when</h2>
            <LinesEditor lines={lines} onChange={setLines} items={items.data ?? []} />
            <ErrorNote error={fieldError("lines")} />
            {isManager && (
              <Checkbox
                label="Already handed over"
                description="Record this as a loan that has just gone out, without a request."
                checked={issueNow}
                onChange={(event) => setIssueNow(event.target.checked)}
              />
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label={issueNow ? "Handed over on" : "Collect from"}
                required
                error={fieldError("needed_from") ?? fieldError("date_out")}
              >
                <Input
                  type="date"
                  value={collect}
                  min={isManager ? undefined : todayISO()}
                  max={issueNow ? todayISO() : undefined}
                  onChange={(event) => setCollect(event.target.value)}
                  required
                />
              </Field>
              <Field label="Due back" required error={fieldError("due_date")}>
                <Input
                  type="date"
                  value={effectiveDue}
                  min={collect}
                  onChange={(event) => setDue(event.target.value)}
                  required
                />
              </Field>
            </div>
            <Field
              label="What is it for?"
              hint="For example the event or activity."
              error={fieldError("purpose")}
            >
              <Textarea value={purpose} onChange={(event) => setPurpose(event.target.value)} />
            </Field>
            <Field label="Remarks" error={fieldError("remarks")}>
              <Textarea value={remarks} onChange={(event) => setRemarks(event.target.value)} rows={2} />
            </Field>
          </Card>

          <ErrorNote error={create.error} />
          <div className="flex gap-2">
            <Button type="submit" loading={create.isPending} disabled={!committee}>
              {issueNow ? "Record loan" : "Submit request"}
            </Button>
            <Button variant="secondary" onClick={() => navigate(-1)}>
              Cancel
            </Button>
          </div>
        </form>
      </QueryGate>
    </>
  );
}
