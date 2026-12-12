import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import { Button, Card, ErrorNote, PageHeader, QueryGate } from "@/components/ui";

const KEY = ["notification-preferences"];

export function NotificationsPage() {
  const prefs = useQuery({ queryKey: KEY, queryFn: () => call(api.GET("/api/v1/me/notifications/")) });
  // Changes are kept here until saved, so people can tick several boxes and save once.
  const [changes, setChanges] = useState<Record<string, boolean>>({});

  const save = useApiMutation(
    () => call(api.PUT("/api/v1/me/notifications/", { body: { preferences: changes } })),
    {
      invalidate: [KEY],
      toastError: false,
      success: "Your email preferences are saved.",
      onSuccess: () => setChanges({}),
    },
  );

  const dirty = Object.keys(changes).length > 0;

  return (
    <>
      <PageHeader
        title="Email notifications"
        subtitle="Choose which emails you receive. Emails about something you asked for, like a decision on your request, are only sent when that is ticked here."
      />
      <QueryGate query={prefs}>
        <Card padded={false} className="max-w-3xl">
          <ul className="divide-y divide-line">
            {prefs.data?.map((preference) => {
              const checked = changes[preference.key] ?? preference.enabled;
              return (
                <li key={preference.key}>
                  <label className="flex cursor-pointer items-start gap-4 px-5 py-4 hover:bg-surface-hover">
                    <input
                      type="checkbox"
                      className="mt-1 size-4 accent-brand"
                      checked={checked}
                      onChange={(event) => {
                        const next = { ...changes };
                        // Ticking it back to what is already saved is not a change.
                        if (event.target.checked === preference.enabled) delete next[preference.key];
                        else next[preference.key] = event.target.checked;
                        setChanges(next);
                      }}
                    />
                    <span>
                      <span className="block font-medium">{preference.label}</span>
                      <span className="block text-[13px] text-ink-muted">{preference.description}</span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
          <div className="space-y-3 border-t border-line p-5">
            <ErrorNote error={save.error} />
            <div className="flex gap-2">
              <Button disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
                Save preferences
              </Button>
              {dirty && (
                <Button variant="secondary" onClick={() => setChanges({})}>
                  Discard changes
                </Button>
              )}
            </div>
          </div>
        </Card>
      </QueryGate>
    </>
  );
}
