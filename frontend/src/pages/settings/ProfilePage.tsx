import { useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { Badge, Button, Card, ErrorNote, Field, Input, PageHeader } from "@/components/ui";
import { PHONE_MAX_LENGTH, TELEGRAM_EXAMPLE, normaliseTelegram } from "@/lib/profile";
import { AppearanceCard } from "./AppearanceCard";
import { AssistantAccessCard } from "./AssistantAccessCard";

export function ProfilePage() {
  const { user } = useAuth();
  const [displayName, setDisplayName] = useState(user?.display_name ?? "");
  const [phone, setPhone] = useState(user?.phone ?? "");
  const [telegram, setTelegram] = useState(user?.telegram ?? "");

  const save = useApiMutation(
    (handle: string) =>
      call(api.PATCH("/api/v1/me/", { body: { display_name: displayName, phone, telegram: handle } })),
    { invalidate: [ME_KEY], toastError: false, success: "Profile saved." },
  );
  const fieldError = (name: string) => (save.error instanceof ApiError ? save.error.fields[name] : undefined);

  if (!user) return null;
  return (
    <>
      <PageHeader
        title="Your profile"
        subtitle="Your email comes from your Microsoft account. Your name is yours to choose."
      />
      <div className="max-w-3xl space-y-6">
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
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Name" required error={fieldError("display_name")}>
                <Input
                  value={displayName}
                  onChange={(event) => setDisplayName(event.target.value)}
                  required
                />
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
                hint={`Your username, starting with @, for example ${TELEGRAM_EXAMPLE}.`}
                error={fieldError("telegram")}
              >
                <Input
                  value={telegram}
                  onChange={(event) => setTelegram(event.target.value)}
                  placeholder={TELEGRAM_EXAMPLE}
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </Field>
              <Field label="Email" hint="Sign-in address. Ask the Operations Support Committee to change it.">
                <Input value={user.email} disabled />
              </Field>
            </div>
            <ErrorNote error={save.error} />
            <Button type="submit" loading={save.isPending}>
              Save profile
            </Button>
          </form>
        </Card>

        <AppearanceCard />

        <Card className="space-y-4">
          <div>
            <h2 className="section-title">Role</h2>
            <p className="mt-1">{user.role.name}</p>
          </div>
          <div>
            <h2 className="section-title">Committees</h2>
            {user.committees.length === 0 ? (
              <p className="mt-1 text-ink-muted">You are not part of any committee yet.</p>
            ) : (
              <p className="mt-2 flex flex-wrap gap-2">
                {user.committees.map((committee) => (
                  <Badge key={committee.id} tone="blue">
                    {committee.name}
                  </Badge>
                ))}
              </p>
            )}
          </div>
        </Card>

        <AssistantAccessCard />
      </div>
    </>
  );
}
