import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { SiteSettings } from "@/api/types";
import { Button, Card, ErrorNote, Field, Input, PageHeader, QueryGate, Select } from "@/components/ui";

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

type Draft = Record<keyof SiteSettings, string>;

const NUMBER_FIELDS = [
  "loan_default_days",
  "due_soon_days",
  "overdue_repeat_days",
  "storage_reminder_days",
  "low_stock_threshold",
  "reminder_hour",
  "digest_weekday",
] as const;

function SettingsForm({ settings }: { settings: SiteSettings }) {
  const [draft, setDraft] = useState<Draft>(
    () =>
      Object.fromEntries(Object.entries(settings).map(([key, value]) => [key, String(value ?? "")])) as Draft,
  );
  const set = (key: keyof Draft, value: string) => setDraft({ ...draft, [key]: value });

  const save = useApiMutation(
    () => {
      const body: Record<string, string | number> = {
        organisation_name: draft.organisation_name,
        operations_email: draft.operations_email,
      };
      for (const key of NUMBER_FIELDS) body[key] = Number(draft[key]);
      return call(api.PATCH("/api/v1/settings/", { body }));
    },
    { invalidate: [["settings"], ["settings-public"]], toastError: false, success: "Settings saved." },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);
  const number = (
    key: (typeof NUMBER_FIELDS)[number],
    label: string,
    hint: string,
    props: { min: number; max?: number },
  ) => (
    <Field label={label} hint={hint} error={fieldError(key)}>
      <Input
        type="number"
        {...props}
        value={draft[key]}
        onChange={(event) => set(key, event.target.value)}
        required
      />
    </Field>
  );

  return (
    <form
      className="max-w-3xl space-y-6"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <Card className="space-y-4">
        <h2 className="section-title">Organisation</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" error={fieldError("organisation_name")}>
            <Input
              value={draft.organisation_name}
              onChange={(event) => set("organisation_name", event.target.value)}
            />
          </Field>
          <Field
            label="OSC email"
            hint="Shown to borrowers, and used as the reply-to address on emails."
            error={fieldError("operations_email")}
          >
            <Input
              type="email"
              value={draft.operations_email}
              onChange={(event) => set("operations_email", event.target.value)}
            />
          </Field>
        </div>
      </Card>

      <Card className="space-y-4">
        <h2 className="section-title">Loans</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          {number(
            "loan_default_days",
            "Usual loan length (days)",
            "Pre-fills the due date on new requests.",
            { min: 1 },
          )}
          {number(
            "due_soon_days",
            "Remind this many days before it is due",
            "The due-soon reminder to borrowers.",
            { min: 0 },
          )}
          {number(
            "overdue_repeat_days",
            "Repeat overdue reminders every (days)",
            "Until the items are back.",
            { min: 1 },
          )}
          {number(
            "low_stock_threshold",
            "Low stock at or below",
            "Alerts the Operations Support Committee. 0 turns it off.",
            { min: 0 },
          )}
        </div>
      </Card>

      <Card className="space-y-4">
        <h2 className="section-title">Storage</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          {number(
            "storage_reminder_days",
            "Remind this many days before removal",
            "Before a committee's expected removal date.",
            { min: 0 },
          )}
        </div>
      </Card>

      <Card className="space-y-4">
        <h2 className="section-title">Schedule</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          {number("reminder_hour", "Send daily reminders after (hour)", "Singapore time, 0 to 23.", {
            min: 0,
            max: 23,
          })}
          <Field
            label="Weekly digest on"
            hint="The Operations Support Committee summary."
            error={fieldError("digest_weekday")}
          >
            <Select
              value={draft.digest_weekday}
              onChange={(event) => set("digest_weekday", event.target.value)}
            >
              {WEEKDAYS.map((day, index) => (
                <option key={day} value={index}>
                  {day}
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </Card>

      <ErrorNote error={save.error} />
      <Button type="submit" loading={save.isPending}>
        Save settings
      </Button>
    </form>
  );
}

export function SettingsPage() {
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => call(api.GET("/api/v1/settings/")) });
  return (
    <>
      <PageHeader title="Settings" subtitle="Reminder timing and organisation details." />
      <QueryGate query={settings}>{settings.data && <SettingsForm settings={settings.data} />}</QueryGate>
    </>
  );
}
