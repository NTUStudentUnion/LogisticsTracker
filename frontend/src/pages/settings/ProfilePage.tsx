import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, api, call } from "@/api/client";
import { TELEGRAM_KEY, useApiMutation, useTelegramStatus } from "@/api/hooks";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { AccountAvatar } from "@/components/AccountAvatar";
import { TelegramInput } from "@/components/TelegramInput";
import { Badge, Button, Card, ErrorNote, Field, Input, PageHeader, TabPanel, Tabs } from "@/components/ui";
import {
  PHONE_MAX_LENGTH,
  TELEGRAM_EXAMPLE,
  normaliseTelegram,
  profileSection,
  type ProfileSection,
} from "@/lib/profile";
import { handleShownAsVerified, readReturn } from "@/lib/telegramLink";
import { useUrlState } from "@/lib/urlState";
import { AppearanceCard } from "./AppearanceCard";
import { AssistantAccessCard } from "./AssistantAccessCard";
import { TelegramCard } from "./TelegramCard";

const TABS = "profile";

/**
 * A person's own page: who they are at the top, then one thing at a time in tabs (their details and how the
 * tracker looks, their Telegram, their AI assistants).
 */
export function ProfilePage() {
  const { user } = useAuth();
  const [state, set] = useUrlState({ section: "details" });
  const [searchParams] = useSearchParams();
  const telegramStatus = useTelegramStatus();
  const data = telegramStatus.data;
  // The same test the Telegram section makes before it draws anything.
  const telegramShown = telegramStatus.isError || Boolean(data && (data.available || data.linked));
  const section = profileSection(state.section, readReturn(searchParams) !== null, telegramShown);

  if (!user) return null;
  const tabs: { value: ProfileSection; label: string }[] = [
    { value: "details", label: "Details" },
    ...(telegramShown ? [{ value: "telegram" as const, label: "Telegram" }] : []),
    { value: "assistants", label: "AI assistants" },
  ];
  return (
    <>
      <PageHeader title="Your profile" />
      <div className="max-w-3xl">
        <Identity />
        <Tabs
          id={TABS}
          label="Parts of your profile"
          tabs={tabs}
          value={section}
          onChange={(value) => set({ section: value })}
        />
        <TabPanel id={TABS} value="details" current={section}>
          <DetailsForm />
          <AppearanceCard />
        </TabPanel>
        <TabPanel id={TABS} value="telegram" current={section}>
          <TelegramCard />
        </TabPanel>
        <TabPanel id={TABS} value="assistants" current={section}>
          <AssistantAccessCard />
        </TabPanel>
      </div>
    </>
  );
}

/** Who is signed in: the things a person cannot change here, said once. */
function Identity() {
  const { user } = useAuth();
  if (!user) return null;
  return (
    <div className="mb-5 flex items-center gap-4">
      <AccountAvatar user={user} className="h-14 min-w-14 shrink-0 text-xl text-sidebar-ink" />
      <div className="min-w-0">
        <p className="text-lg leading-tight font-semibold break-words">{user.display_name}</p>
        <p className="text-sm break-all text-ink-muted">{user.email}</p>
        <p className="mt-1.5 flex flex-wrap gap-1.5">
          <Badge tone="neutral">
            <span className="sr-only">Role: </span>
            {user.role.name}
          </Badge>
          {user.committees.map((committee) => (
            <Badge key={committee.id} tone="blue">
              <span className="sr-only">Committee: </span>
              {committee.name}
            </Badge>
          ))}
          {user.committees.length === 0 && <span className="text-xs text-ink-muted">No committee yet</span>}
        </p>
      </div>
    </div>
  );
}

/** The name, phone number and Telegram handle: what a person may change about themselves. */
function DetailsForm() {
  const { user } = useAuth();
  const [displayName, setDisplayName] = useState(user?.display_name ?? "");
  const [phone, setPhone] = useState(user?.phone ?? "");
  const [telegram, setTelegram] = useState(user?.telegram ?? "");
  const telegramStatus = useTelegramStatus();

  // Linking Telegram can fill the handle in, or change it, on the server: when the saved handle changes, the box
  // follows it (an edit that is not saved yet is only replaced then, never by an unrelated refetch).
  const savedTelegram = user?.telegram ?? "";
  const [seenTelegram, setSeenTelegram] = useState(savedTelegram);
  if (savedTelegram !== seenTelegram) {
    setSeenTelegram(savedTelegram);
    setTelegram(savedTelegram);
  }

  const save = useApiMutation(
    (handle: string) =>
      call(api.PATCH("/api/v1/me/", { body: { display_name: displayName, phone, telegram: handle } })),
    // The handle is checked against the linked Telegram account, so what it says about it changes with the save.
    { invalidate: [ME_KEY, TELEGRAM_KEY], toastError: false, success: "Profile saved." },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);

  return (
    <Card>
      <form
        className="space-y-4"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          // "example" and a t.me link become "@example"; anything that still is not a handle is refused by the server.
          const handle = normaliseTelegram(telegram);
          setTelegram(handle);
          save.mutate(handle);
        }}
      >
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Name" required error={fieldError("display_name")}>
            <Input value={displayName} onChange={(event) => setDisplayName(event.target.value)} required />
          </Field>
          <Field
            label="Phone"
            hint="Shared with the Operations Support Committee on loans you make."
            error={fieldError("phone")}
          >
            <Input
              type="tel"
              value={phone}
              onChange={(event) => setPhone(event.target.value)}
              maxLength={PHONE_MAX_LENGTH}
            />
          </Field>
          <Field
            label="Telegram"
            hint={`Your username, for example ${TELEGRAM_EXAMPLE}.`}
            error={fieldError("telegram")}
          >
            <span className="flex items-center gap-2">
              <TelegramInput value={telegram} onValueChange={setTelegram} className="min-w-0 flex-1" />
              {/* Only while the box still holds the handle that was checked: an edit is not verified until saved. */}
              {handleShownAsVerified(telegramStatus.data, telegram) && <Badge tone="teal">Verified</Badge>}
            </span>
          </Field>
        </div>
        <ErrorNote error={save.error} />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Button type="submit" loading={save.isPending}>
            Save profile
          </Button>
          <p className="text-sm text-ink-muted">
            Ask the Operations Support Committee to change your email, role or committees.
          </p>
        </div>
      </form>
    </Card>
  );
}
