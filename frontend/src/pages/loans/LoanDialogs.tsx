import { useRef, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { LOAN_KEYS, useApiMutation, useConditions, useItemOptions } from "@/api/hooks";
import type { Loan, LoanUpdate } from "@/api/types";
import { ItemThumb } from "@/components/ItemThumb";
import { Button, ErrorNote, Field, Input, Modal, Select, Textarea } from "@/components/ui";
import { formatDate, todayISO } from "@/lib/format";
import { LinesEditor, newLine, toLines, type LineDraft } from "./LinesEditor";

interface DialogProps {
  loan: Loan;
  open: boolean;
  onClose: () => void;
}

const loanPath = (loan: Loan) => ({ params: { path: { id: loan.id } } });

// --- Approve -------------------------------------------------------------------------------------
export function ApproveDialog({ loan, open, onClose }: DialogProps) {
  const items = useItemOptions(open);
  const [note, setNote] = useState("");
  const [qty, setQty] = useState<Record<number, string>>({});

  const approve = useApiMutation(
    () => {
      const lines = loan.lines
        .filter((line) => qty[line.id] !== undefined && Number(qty[line.id]) !== line.qty)
        .map((line) => ({ line: line.id, qty: Number(qty[line.id]) }));
      return call(api.POST("/api/v1/loans/{id}/approve/", { ...loanPath(loan), body: { note, lines } }));
    },
    { invalidate: LOAN_KEYS, toastError: false, success: "Loan approved.", onSuccess: onClose },
  );

  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Approve this request"
      description="The items are reserved for the borrower and they are emailed. You can approve fewer than they asked for."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={approve.isPending} onClick={() => approve.mutate()}>
            Approve
          </Button>
        </>
      }
    >
      <div className="space-y-2">
        {loan.lines.map((line) => {
          const item = items.data?.find((candidate) => candidate.id === line.item);
          return (
            <div key={line.id} className="flex items-center justify-between gap-3">
              <span className="flex min-w-0 items-center gap-3">
                <ItemThumb src={item?.cover} name={line.item_name} size="sm" />
                <span className="min-w-0">
                  <span className="font-medium">{line.item_name}</span>
                  {item && <span className="block text-xs text-ink-muted">{item.available} available</span>}
                </span>
              </span>
              <Input
                aria-label={`Quantity of ${line.item_name}`}
                type="number"
                min={1}
                max={item?.available}
                className="w-24"
                value={qty[line.id] ?? String(line.qty)}
                onChange={(event) => setQty({ ...qty, [line.id]: event.target.value })}
              />
            </div>
          );
        })}
      </div>
      <Field label="Note to the borrower" hint="Optional, for example where and when to collect.">
        <Textarea value={note} onChange={(event) => setNote(event.target.value)} rows={2} />
      </Field>
      <ErrorNote error={approve.error} />
    </Modal>
  );
}

// --- Reject / cancel -----------------------------------------------------------------------------
export function RejectDialog({ loan, open, onClose }: DialogProps) {
  const [note, setNote] = useState("");
  const noteRef = useRef<HTMLTextAreaElement>(null);
  const reject = useApiMutation(
    () => call(api.POST("/api/v1/loans/{id}/reject/", { ...loanPath(loan), body: { note } })),
    { invalidate: LOAN_KEYS, toastError: false, success: "Request rejected.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Reject this request"
      initialFocus={noteRef}
      description="The borrower is emailed your reason, so tell them what to change."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Back
          </Button>
          <Button
            variant="danger"
            loading={reject.isPending}
            disabled={!note.trim()}
            onClick={() => reject.mutate()}
          >
            Reject request
          </Button>
        </>
      }
    >
      <Field label="Reason" required>
        <Textarea ref={noteRef} value={note} onChange={(event) => setNote(event.target.value)} rows={3} />
      </Field>
      <ErrorNote error={reject.error} />
    </Modal>
  );
}

export function CancelDialog({ loan, open, onClose, byManager }: DialogProps & { byManager: boolean }) {
  const [note, setNote] = useState("");
  const cancel = useApiMutation(
    () => call(api.POST("/api/v1/loans/{id}/cancel/", { ...loanPath(loan), body: { note } })),
    { invalidate: LOAN_KEYS, toastError: false, success: "Loan cancelled.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Cancel this loan"
      description={
        loan.status === "approved"
          ? "The reserved items are released."
          : "The request is closed and cannot be reopened."
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Keep it
          </Button>
          <Button variant="danger" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            Cancel loan
          </Button>
        </>
      }
    >
      {byManager && (
        <Field label="Note to the borrower" hint="Optional.">
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} rows={2} />
        </Field>
      )}
      <ErrorNote error={cancel.error} />
    </Modal>
  );
}

// --- Hand over -----------------------------------------------------------------------------------
export function IssueDialog({ loan, open, onClose }: DialogProps) {
  const [dateOut, setDateOut] = useState(todayISO());
  const issue = useApiMutation(
    () => call(api.POST("/api/v1/loans/{id}/issue/", { ...loanPath(loan), body: { date_out: dateOut } })),
    { invalidate: LOAN_KEYS, toastError: false, success: "Marked as handed over.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Hand the items over"
      description="The items leave the store room and the borrower is emailed."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={issue.isPending} onClick={() => issue.mutate()}>
            Hand over
          </Button>
        </>
      }
    >
      <Field label="Handed over on" required>
        <Input
          type="date"
          value={dateOut}
          max={todayISO()}
          onChange={(event) => setDateOut(event.target.value)}
        />
      </Field>
      <ErrorNote error={issue.error} />
    </Modal>
  );
}

// --- Returns -------------------------------------------------------------------------------------
interface ReturnRow {
  qty: string;
  condition: string;
  remarks: string;
}

export function ReturnDialog({ loan, open, onClose }: DialogProps) {
  const conditions = useConditions();
  const active = (conditions.data ?? []).filter((condition) => condition.is_active);
  const defaultCondition = String(
    active.find((condition) => condition.name === "Good")?.id ?? active[0]?.id ?? "",
  );
  const outstanding = loan.lines.filter((line) => line.outstanding > 0);

  const [date, setDate] = useState(todayISO());
  const [rows, setRows] = useState<Record<number, ReturnRow>>({});
  const row = (lineId: number, fallbackQty: number): ReturnRow =>
    rows[lineId] ?? { qty: String(fallbackQty), condition: defaultCondition, remarks: "" };
  const patch = (lineId: number, fallbackQty: number, change: Partial<ReturnRow>) =>
    setRows({ ...rows, [lineId]: { ...row(lineId, fallbackQty), ...change } });

  const entries = outstanding
    .map((line) => ({ line, state: row(line.id, line.outstanding) }))
    .filter(({ state }) => Number(state.qty) > 0);

  const record = useApiMutation(
    () =>
      call(
        api.POST("/api/v1/loans/{id}/returns/", {
          ...loanPath(loan),
          body: {
            returns: entries.map(({ line, state }) => ({
              line: line.id,
              qty: Number(state.qty),
              condition: Number(state.condition || defaultCondition),
              date,
              remarks: state.remarks,
            })),
          },
        }),
      ),
    { invalidate: LOAN_KEYS, toastError: false, success: "Return recorded.", onSuccess: onClose },
  );

  const effect = (conditionId: string) => {
    const condition = active.find((candidate) => String(candidate.id) === conditionId);
    if (condition?.stock_effect === "damaged") return "Counted as damaged stock.";
    if (condition?.stock_effect === "lost") return "Written off from what we own.";
    return "";
  };

  return (
    <Modal
      wide
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Record a return"
      description="Enter how many of each item came back. Leave a quantity at 0 for items that are still out; you can record more later."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={record.isPending} disabled={entries.length === 0} onClick={() => record.mutate()}>
            Record return
          </Button>
        </>
      }
    >
      <Field label="Returned on" required className="max-w-56">
        <Input type="date" value={date} max={todayISO()} onChange={(event) => setDate(event.target.value)} />
      </Field>
      <div className="space-y-3">
        {outstanding.map((line) => {
          const state = row(line.id, line.outstanding);
          return (
            <div key={line.id} className="rounded-lg border border-line p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="font-medium">{line.item_name}</span>
                <span className="text-sm text-ink-muted">{line.outstanding} still out</span>
              </div>
              <div className="grid gap-2 sm:grid-cols-[6rem_1fr_1fr]">
                <Input
                  aria-label={`Quantity of ${line.item_name} returned`}
                  type="number"
                  min={0}
                  max={line.outstanding}
                  value={state.qty}
                  onChange={(event) => patch(line.id, line.outstanding, { qty: event.target.value })}
                />
                <Select
                  aria-label={`Condition of ${line.item_name}`}
                  value={state.condition || defaultCondition}
                  onChange={(event) => patch(line.id, line.outstanding, { condition: event.target.value })}
                >
                  {active.map((condition) => (
                    <option key={condition.id} value={condition.id}>
                      {condition.name}
                    </option>
                  ))}
                </Select>
                <Input
                  aria-label={`Remarks on ${line.item_name}`}
                  placeholder="Remarks (optional)"
                  value={state.remarks}
                  onChange={(event) => patch(line.id, line.outstanding, { remarks: event.target.value })}
                />
              </div>
              {effect(state.condition || defaultCondition) && (
                <p className="mt-1 text-xs text-danger">{effect(state.condition || defaultCondition)}</p>
              )}
            </div>
          );
        })}
      </div>
      <ErrorNote error={record.error} />
    </Modal>
  );
}

// --- Edit ----------------------------------------------------------------------------------------
export function EditDialog({ loan, open, onClose }: DialogProps) {
  const beforeHandOver = loan.status === "requested" || loan.status === "approved";
  const items = useItemOptions(open && beforeHandOver);
  const [fields, setFields] = useState({
    contact_name: loan.contact_name,
    contact_email: loan.contact_email ?? "",
    contact_phone: loan.contact_phone ?? "",
    purpose: loan.purpose ?? "",
    remarks: loan.remarks ?? "",
    needed_from: loan.needed_from,
    due_date: loan.due_date,
  });
  const [lines, setLines] = useState<LineDraft[]>(() =>
    loan.lines.map((line) => newLine(String(line.item), String(line.qty))),
  );

  // An approved loan's own reservation counts as available to itself.
  const availableByItem: Record<number, number> = {};
  for (const line of loan.lines) {
    const item = items.data?.find((candidate) => candidate.id === line.item);
    if (item) availableByItem[item.id] = item.available + (loan.status === "approved" ? line.qty : 0);
  }

  const save = useApiMutation(
    () => {
      // Send only what changed: the server rejects, for example, an unchanged past collection date.
      const body: LoanUpdate = {};
      for (const key of Object.keys(fields) as (keyof typeof fields)[]) {
        const original = (loan[key] ?? "") as string;
        if (fields[key] !== original && (beforeHandOver || key !== "needed_from")) {
          (body as Record<string, string>)[key] = fields[key];
        }
      }
      const edited = toLines(lines);
      const original = loan.lines.map((line) => ({ item: line.item, qty: line.qty }));
      if (beforeHandOver && JSON.stringify(edited) !== JSON.stringify(original)) body.lines = edited;
      return call(api.PATCH("/api/v1/loans/{id}/", { ...loanPath(loan), body }));
    },
    { invalidate: LOAN_KEYS, toastError: false, success: "Loan updated.", onSuccess: onClose },
  );

  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);
  const set = (key: keyof typeof fields, value: string) => setFields({ ...fields, [key]: value });

  return (
    <Modal
      wide
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={`Edit ${loan.reference}`}
      description={
        beforeHandOver
          ? "Change the details or the items."
          : "The items have been handed over, so only the details and the due date can change."
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="edit-loan" loading={save.isPending}>
            Save changes
          </Button>
        </>
      }
    >
      <form
        id="edit-loan"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        {beforeHandOver && (
          <LinesEditor
            lines={lines}
            onChange={setLines}
            items={items.data ?? []}
            availableByItem={availableByItem}
          />
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          {beforeHandOver && (
            <Field label="Collect from" error={fieldError("needed_from")}>
              <Input
                type="date"
                value={fields.needed_from}
                onChange={(event) => set("needed_from", event.target.value)}
              />
            </Field>
          )}
          <Field
            label="Due back"
            hint={`Currently ${formatDate(loan.due_date)}.`}
            error={fieldError("due_date")}
          >
            <Input
              type="date"
              value={fields.due_date}
              onChange={(event) => set("due_date", event.target.value)}
            />
          </Field>
          <Field label="Contact person" error={fieldError("contact_name")}>
            <Input
              value={fields.contact_name}
              onChange={(event) => set("contact_name", event.target.value)}
            />
          </Field>
          <Field label="Contact email" error={fieldError("contact_email")}>
            <Input
              type="email"
              value={fields.contact_email}
              onChange={(event) => set("contact_email", event.target.value)}
            />
          </Field>
          <Field label="Contact phone" error={fieldError("contact_phone")}>
            <Input
              type="tel"
              value={fields.contact_phone}
              onChange={(event) => set("contact_phone", event.target.value)}
            />
          </Field>
        </div>
        <Field label="What is it for?">
          <Textarea
            value={fields.purpose}
            onChange={(event) => set("purpose", event.target.value)}
            rows={2}
          />
        </Field>
        <Field label="Remarks">
          <Textarea
            value={fields.remarks}
            onChange={(event) => set("remarks", event.target.value)}
            rows={2}
          />
        </Field>
        <ErrorNote error={save.error} />
      </form>
    </Modal>
  );
}
