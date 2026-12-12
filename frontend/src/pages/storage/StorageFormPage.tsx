import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api, call } from "@/api/client";
import { STORAGE_KEYS, useApiMutation, useCommittees, useLocations } from "@/api/hooks";
import type { StorageCreate } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import {
  Button,
  Card,
  Checkbox,
  ErrorNote,
  Field,
  Input,
  PageHeader,
  Select,
  Textarea,
} from "@/components/ui";
import { todayISO } from "@/lib/format";

export function StorageFormPage() {
  const { user, can } = useAuth();
  const navigate = useNavigate();
  const [preset] = useSearchParams();
  const isManager = can("storage.manage");
  const committees = useCommittees();
  const locations = useLocations();

  const own = user?.committees ?? [];
  const options = isManager ? (committees.data ?? []).filter((c) => c.is_active) : own;

  const [direction, setDirection] = useState<"put_in" | "took_out">(
    preset.get("direction") === "took_out" ? "took_out" : "put_in",
  );
  const [committee, setCommittee] = useState(
    preset.get("committee") ?? (own.length === 1 ? String(own[0]!.id) : ""),
  );
  const [name, setName] = useState(preset.get("name") ?? "");
  const [location, setLocation] = useState(preset.get("location") ?? "");
  const [qty, setQty] = useState("1");
  const [contactName, setContactName] = useState(user?.display_name ?? "");
  const [contactEmail, setContactEmail] = useState(user?.email ?? "");
  const [removeBy, setRemoveBy] = useState("");
  const [remarks, setRemarks] = useState("");
  const [recordNow, setRecordNow] = useState(false);
  const [doneOn, setDoneOn] = useState(todayISO());

  // A take-out is for something the committee actually has stored, so offer exactly those.
  const stored = useQuery({
    queryKey: ["storage-items", "for-form", committee],
    queryFn: () =>
      call(api.GET("/api/v1/storage/items/", { params: { query: { committee: Number(committee) } } })),
    enabled: direction === "took_out" && committee !== "",
  });
  const chosen = stored.data?.find((item) => item.name === name && String(item.location) === location);

  const create = useApiMutation(
    (body: StorageCreate) => call(api.POST("/api/v1/storage/entries/", { body })),
    {
      invalidate: STORAGE_KEYS,
      toastError: false,
      success: "Storage entry saved.",
      onSuccess: (entry) => navigate(`/storage/requests/${entry.id}`),
    },
  );
  const fieldError = (field: string) =>
    create.error instanceof ApiError ? create.error.fields[field] : undefined;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate({
      committee: Number(committee),
      direction,
      name,
      qty: Number(qty),
      location: Number(location),
      contact_name: contactName,
      contact_email: contactEmail,
      remove_by: direction === "put_in" && removeBy ? removeBy : null,
      remarks,
      record_now: recordNow,
      date: recordNow ? doneOn : null,
    });
  };

  const pickStored = (value: string) => {
    const item = stored.data?.find((candidate) => `${candidate.location}|${candidate.name}` === value);
    if (item) {
      setName(item.name);
      setLocation(String(item.location));
      setQty((current) => String(Math.min(Number(current) || 1, item.stored_qty)));
    } else {
      setName("");
    }
  };

  return (
    <>
      <PageHeader
        title={recordNow ? "Record storage" : "New storage request"}
        subtitle={
          recordNow
            ? "Record items that have already gone in or out."
            : "The Operations Support Committee will review your request and email you its decision."
        }
      />
      <form onSubmit={submit} className="max-w-3xl space-y-6">
        <Card className="space-y-4">
          <fieldset>
            <legend className="mb-2 text-[13px] font-medium">What do you want to do?</legend>
            <div className="flex gap-3">
              {(
                [
                  ["put_in", "Put items in storage"],
                  ["took_out", "Take items out"],
                ] as const
              ).map(([value, label]) => (
                <label
                  key={value}
                  className={
                    "flex-1 cursor-pointer rounded-lg border px-4 py-3 font-medium " +
                    (direction === value
                      ? "border-brand bg-surface-hover text-brand"
                      : "border-line-strong bg-surface hover:bg-surface-hover")
                  }
                >
                  <input
                    type="radio"
                    name="direction"
                    value={value}
                    checked={direction === value}
                    onChange={() => {
                      setDirection(value);
                      setName("");
                      setLocation("");
                    }}
                    className="mr-2 accent-brand"
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>

          <Field label="Committee" required error={fieldError("committee")}>
            <Select
              value={committee}
              onChange={(event) => {
                setCommittee(event.target.value);
                setName("");
              }}
              required
            >
              <option value="">Choose a committee…</option>
              {options.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.name}
                </option>
              ))}
            </Select>
          </Field>

          {direction === "took_out" ? (
            <>
              <Field label="Item to take out" required error={fieldError("name")}>
                <Select
                  value={chosen ? `${chosen.location}|${chosen.name}` : ""}
                  onChange={(event) => pickStored(event.target.value)}
                  required
                  disabled={!committee}
                >
                  <option value="">
                    {committee ? "Choose an item in storage…" : "Choose a committee first"}
                  </option>
                  {stored.data?.map((item) => (
                    <option key={`${item.location}|${item.name}`} value={`${item.location}|${item.name}`}>
                      {item.name} · {item.location_name} · {item.stored_qty} stored
                    </option>
                  ))}
                </Select>
              </Field>
              {committee && stored.data?.length === 0 && (
                <ErrorNote error="This committee has nothing in storage to take out." />
              )}
            </>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Item" required error={fieldError("name")}>
                <Input
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  required
                  maxLength={120}
                />
              </Field>
              <Field label="Where will it be kept?" required error={fieldError("location")}>
                <Select value={location} onChange={(event) => setLocation(event.target.value)} required>
                  <option value="">Choose a location…</option>
                  {locations.data
                    ?.filter((option) => option.is_active)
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
            <Field
              label="Quantity"
              required
              hint={chosen ? `${chosen.stored_qty} in storage.` : undefined}
              error={fieldError("qty")}
            >
              <Input
                type="number"
                min={1}
                max={chosen?.stored_qty}
                value={qty}
                onChange={(event) => setQty(event.target.value)}
                required
              />
            </Field>
            {direction === "put_in" && (
              <Field
                label="Expected removal date"
                hint="Optional. We will remind you before this date."
                error={fieldError("remove_by")}
              >
                <Input
                  type="date"
                  value={removeBy}
                  min={todayISO()}
                  onChange={(event) => setRemoveBy(event.target.value)}
                />
              </Field>
            )}
          </div>
        </Card>

        <Card className="space-y-4">
          <h2 className="section-title">Contact</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Contact person" required error={fieldError("contact_name")}>
              <Input value={contactName} onChange={(event) => setContactName(event.target.value)} required />
            </Field>
            <Field
              label="Contact email"
              hint="Updates are also sent here."
              error={fieldError("contact_email")}
            >
              <Input
                type="email"
                value={contactEmail}
                onChange={(event) => setContactEmail(event.target.value)}
              />
            </Field>
          </div>
          <Field label="Remarks" error={fieldError("remarks")}>
            <Textarea value={remarks} onChange={(event) => setRemarks(event.target.value)} rows={2} />
          </Field>
          {isManager && (
            <>
              <Checkbox
                label="Already done"
                description="Record this as something that has just happened, without a request."
                checked={recordNow}
                onChange={(event) => setRecordNow(event.target.checked)}
              />
              {recordNow && (
                <Field label="Happened on" required className="max-w-56" error={fieldError("date")}>
                  <Input
                    type="date"
                    value={doneOn}
                    max={todayISO()}
                    onChange={(event) => setDoneOn(event.target.value)}
                  />
                </Field>
              )}
            </>
          )}
        </Card>

        <ErrorNote error={create.error} />
        <div className="flex gap-2">
          <Button type="submit" loading={create.isPending} disabled={!committee || !name || !location}>
            {recordNow ? "Record" : "Submit request"}
          </Button>
          <Button variant="secondary" onClick={() => navigate(-1)}>
            Cancel
          </Button>
        </div>
      </form>
    </>
  );
}
