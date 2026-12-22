import { useRef, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { STORAGE_KEYS, useApiMutation, useLocations } from "@/api/hooks";
import type { StorageEntry, StorageUpdate } from "@/api/types";
import { Button, ErrorNote, Field, Input, Modal, Select, Textarea } from "@/components/ui";
import { todayISO } from "@/lib/format";

interface DialogProps {
  entry: StorageEntry;
  open: boolean;
  onClose: () => void;
}

const entryPath = (entry: StorageEntry) => ({ params: { path: { id: entry.id } } });

export function ApproveDialog({ entry, open, onClose }: DialogProps) {
  const [note, setNote] = useState("");
  const approve = useApiMutation(
    () => call(api.POST("/api/v1/storage/entries/{id}/approve/", { ...entryPath(entry), body: { note } })),
    { invalidate: STORAGE_KEYS, toastError: false, success: "Request approved.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Approve this request"
      description="The committee is emailed. Nothing changes in storage until you record that the items went in or out."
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
      <Field label="Note to the committee" hint="Optional, for example when to bring or collect the items.">
        <Textarea value={note} onChange={(event) => setNote(event.target.value)} rows={2} />
      </Field>
      <ErrorNote error={approve.error} />
    </Modal>
  );
}

export function RejectDialog({ entry, open, onClose }: DialogProps) {
  const [note, setNote] = useState("");
  const noteRef = useRef<HTMLTextAreaElement>(null);
  const reject = useApiMutation(
    () => call(api.POST("/api/v1/storage/entries/{id}/reject/", { ...entryPath(entry), body: { note } })),
    { invalidate: STORAGE_KEYS, toastError: false, success: "Request rejected.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Reject this request"
      initialFocus={noteRef}
      description="The committee is emailed your reason."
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

export function CancelDialog({ entry, open, onClose, byManager }: DialogProps & { byManager: boolean }) {
  const [note, setNote] = useState("");
  const cancel = useApiMutation(
    () => call(api.POST("/api/v1/storage/entries/{id}/cancel/", { ...entryPath(entry), body: { note } })),
    { invalidate: STORAGE_KEYS, toastError: false, success: "Request cancelled.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Cancel this request"
      description="It is closed and cannot be reopened."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Keep it
          </Button>
          <Button variant="danger" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            Cancel request
          </Button>
        </>
      }
    >
      {byManager && (
        <Field label="Note to the committee" hint="Optional.">
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} rows={2} />
        </Field>
      )}
      <ErrorNote error={cancel.error} />
    </Modal>
  );
}

export function CompleteDialog({ entry, open, onClose }: DialogProps) {
  const [date, setDate] = useState(todayISO());
  const putIn = entry.direction === "put_in";
  const complete = useApiMutation(
    () => call(api.POST("/api/v1/storage/entries/{id}/complete/", { ...entryPath(entry), body: { date } })),
    { invalidate: STORAGE_KEYS, toastError: false, success: "Recorded.", onSuccess: onClose },
  );
  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={putIn ? "Record items put in" : "Record items taken out"}
      description={`${entry.qty} × ${entry.name} ${putIn ? "is now stored for" : "leaves storage for"} ${entry.committee_name}. The committee is emailed a confirmation.`}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={complete.isPending} onClick={() => complete.mutate()}>
            {putIn ? "Record put-in" : "Record take-out"}
          </Button>
        </>
      }
    >
      <Field label="Happened on" required>
        <Input type="date" value={date} max={todayISO()} onChange={(event) => setDate(event.target.value)} />
      </Field>
      <ErrorNote error={complete.error} />
    </Modal>
  );
}

export function EditDialog({ entry, open, onClose }: DialogProps) {
  const locations = useLocations();
  const completed = entry.status === "completed";
  const [fields, setFields] = useState({
    name: entry.name,
    qty: String(entry.qty),
    location: String(entry.location),
    contact_name: entry.contact_name,
    contact_email: entry.contact_email ?? "",
    remove_by: entry.remove_by ?? "",
    remarks: entry.remarks ?? "",
  });
  const set = (key: keyof typeof fields, value: string) => setFields({ ...fields, [key]: value });

  const save = useApiMutation(
    () => {
      // Only send what changed, so an unchanged (now past) removal date is not re-validated.
      const body: StorageUpdate = {};
      if (fields.name !== entry.name) body.name = fields.name;
      if (Number(fields.qty) !== entry.qty) body.qty = Number(fields.qty);
      if (Number(fields.location) !== entry.location) body.location = Number(fields.location);
      if (fields.contact_name !== entry.contact_name) body.contact_name = fields.contact_name;
      if (fields.contact_email !== (entry.contact_email ?? "")) body.contact_email = fields.contact_email;
      if (fields.remove_by !== (entry.remove_by ?? "")) body.remove_by = fields.remove_by || null;
      if (fields.remarks !== (entry.remarks ?? "")) body.remarks = fields.remarks;
      return call(api.PATCH("/api/v1/storage/entries/{id}/", { ...entryPath(entry), body }));
    },
    { invalidate: STORAGE_KEYS, toastError: false, success: "Entry updated.", onSuccess: onClose },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);

  return (
    <Modal
      wide
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={`Edit ${entry.reference}`}
      description={
        completed
          ? "This has been recorded, so only the contact details, removal date and remarks can change."
          : "Change the details of the request."
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="edit-storage" loading={save.isPending}>
            Save changes
          </Button>
        </>
      }
    >
      <form
        id="edit-storage"
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        {!completed && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Item" error={fieldError("name")}>
              <Input value={fields.name} onChange={(event) => set("name", event.target.value)} />
            </Field>
            <Field label="Quantity" error={fieldError("qty")}>
              <Input
                type="number"
                min={1}
                value={fields.qty}
                onChange={(event) => set("qty", event.target.value)}
              />
            </Field>
            <Field label="Location" error={fieldError("location")}>
              <Select value={fields.location} onChange={(event) => set("location", event.target.value)}>
                {locations.data
                  ?.filter((option) => option.is_active || option.id === entry.location)
                  .map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.name}
                    </option>
                  ))}
              </Select>
            </Field>
          </div>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          {entry.direction === "put_in" && (
            <Field label="Expected removal date" error={fieldError("remove_by")}>
              <Input
                type="date"
                value={fields.remove_by}
                onChange={(event) => set("remove_by", event.target.value)}
              />
            </Field>
          )}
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
        </div>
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
