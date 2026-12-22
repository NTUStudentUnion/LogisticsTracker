import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { TELEGRAM_PREFERENCES_KEY, useApiMutation, useTelegramStatus } from "@/api/hooks";
import type { Preference } from "@/api/types";
import { Button, Card, ErrorNote, PageHeader, QueryGate, Table, Td, Th, useToast } from "@/components/ui";

const KEY = ["notification-preferences"];

/** Choices not saved yet, by category: only what differs from what is saved. */
type Changes = Record<string, boolean>;

/** `changes` with this box ticked or cleared. Ticking it back to what is already saved is not a change. */
function withChoice(changes: Changes, preference: Preference, checked: boolean): Changes {
  const next = { ...changes };
  if (checked === preference.enabled) delete next[preference.key];
  else next[preference.key] = checked;
  return next;
}

const hasChanges = (changes: Changes) => Object.keys(changes).length > 0;

export function NotificationsPage() {
  const status = useTelegramStatus();
  const linked = status.data?.linked === true;
  const prefs = useQuery({ queryKey: KEY, queryFn: () => call(api.GET("/api/v1/me/notifications/")) });
  // Telegram is chosen on its own, and only means something once an account is linked.
  const telegramPrefs = useQuery({
    queryKey: TELEGRAM_PREFERENCES_KEY,
    queryFn: () => call(api.GET("/api/v1/me/notifications/telegram/")),
    enabled: linked,
  });
  const queryClient = useQueryClient();
  const toast = useToast();
  // Changes are kept here until saved, so people can tick several boxes and save once.
  const [changes, setChanges] = useState<Changes>({});
  const [telegramChanges, setTelegramChanges] = useState<Changes>({});

  const save = useApiMutation(
    async () => {
      // Email first, then Telegram. Each is forgotten as soon as it is saved (and its list brought up to date from
      // the reply), so if the second fails only that one stays marked as changed, and the first is not shown undone.
      if (hasChanges(changes)) {
        const saved = await call(api.PUT("/api/v1/me/notifications/", { body: { preferences: changes } }));
        queryClient.setQueryData(KEY, saved);
        setChanges({});
      }
      if (linked && hasChanges(telegramChanges)) {
        const saved = await call(
          api.PUT("/api/v1/me/notifications/telegram/", { body: { preferences: telegramChanges } }),
        );
        queryClient.setQueryData(TELEGRAM_PREFERENCES_KEY, saved);
        setTelegramChanges({});
      }
    },
    {
      invalidate: [KEY, TELEGRAM_PREFERENCES_KEY],
      toastError: false,
      onSuccess: () =>
        toast.success(
          linked ? "Your notification preferences are saved." : "Your email preferences are saved.",
        ),
    },
  );

  const showTelegram = linked && telegramPrefs.data !== undefined;
  const telegramByKey = new Map((telegramPrefs.data ?? []).map((preference) => [preference.key, preference]));
  const dirty = hasChanges(changes) || (linked && hasChanges(telegramChanges));
  const discard = () => {
    setChanges({});
    setTelegramChanges({});
  };

  return (
    <>
      <PageHeader
        title={linked ? "Notifications" : "Email notifications"}
        subtitle={
          linked
            ? "Choose which messages you receive by email and on Telegram, each on its own. Messages about something you asked for, like a decision on your request, are only sent when that is ticked here. Telegram messages are short summaries."
            : "Choose which emails you receive. Emails about something you asked for, like a decision on your request, are only sent when that is ticked here."
        }
      />
      <QueryGate
        query={{
          isPending: prefs.isPending || status.isPending || (linked && telegramPrefs.isPending),
          isError: prefs.isError,
          error: prefs.error,
        }}
      >
        <Card padded={false} className="max-w-3xl">
          {linked && telegramPrefs.isError && (
            <div className="border-b border-line p-5">
              <ErrorNote error={telegramPrefs.error} />
              <p className="mt-2 text-sm text-ink-muted">
                Your Telegram choices could not be loaded, so only the email choices are shown. Reload the
                page to try again.
              </p>
            </div>
          )}
          {showTelegram ? (
            <Table>
              <caption className="sr-only">What you are sent, by email and on Telegram</caption>
              <thead>
                <tr>
                  <Th>Message</Th>
                  <Th className="w-24 text-center">Email</Th>
                  <Th className="w-24 text-center">Telegram</Th>
                </tr>
              </thead>
              <tbody>
                {prefs.data?.map((preference) => {
                  const telegram = telegramByKey.get(preference.key);
                  return (
                    <tr key={preference.key} className="hover:bg-surface-hover">
                      <th
                        scope="row"
                        className="border-b border-line px-4 py-3 text-left align-top font-normal"
                      >
                        <span className="block font-medium">{preference.label}</span>
                        <span className="block text-sm text-ink-muted">{preference.description}</span>
                      </th>
                      <Td className="text-center">
                        <ChoiceBox
                          label={`${preference.label}: by email`}
                          checked={changes[preference.key] ?? preference.enabled}
                          onChange={(checked) => setChanges(withChoice(changes, preference, checked))}
                        />
                      </Td>
                      <Td className="text-center">
                        {telegram ? (
                          <ChoiceBox
                            label={`${preference.label}: on Telegram`}
                            checked={telegramChanges[telegram.key] ?? telegram.enabled}
                            onChange={(checked) =>
                              setTelegramChanges(withChoice(telegramChanges, telegram, checked))
                            }
                          />
                        ) : (
                          <span className="text-ink-muted" aria-hidden>
                            –
                          </span>
                        )}
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          ) : (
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
                        onChange={(event) =>
                          setChanges(withChoice(changes, preference, event.target.checked))
                        }
                      />
                      <span>
                        <span className="block font-medium">{preference.label}</span>
                        <span className="block text-sm text-ink-muted">{preference.description}</span>
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
          {status.data?.available && !linked && (
            <p className="border-t border-line px-5 py-3 text-sm text-ink-muted">
              Want these on Telegram as well?{" "}
              <Link to="/settings/profile?section=telegram" className="font-medium text-brand underline">
                Link your Telegram account
              </Link>{" "}
              on your profile.
            </p>
          )}
          <div className="space-y-3 border-t border-line p-5">
            <ErrorNote error={save.error} />
            <div className="flex gap-2">
              <Button disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
                Save preferences
              </Button>
              {dirty && (
                <Button variant="secondary" onClick={discard}>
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

/** One tick box in the table: its name says which message and which way it is sent, and the cell around it is the click target. */
function ChoiceBox({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="inline-flex cursor-pointer p-2">
      <input
        type="checkbox"
        className="size-4 accent-brand"
        aria-label={label}
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
    </label>
  );
}
