import { useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { Me } from "@/api/types";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { BrandBanner } from "@/components/BrandBanner";
import { Button, ErrorNote, Field, Input } from "@/components/ui";
import { DISPLAY_NAME_MAX_LENGTH, displayNameProblem } from "@/lib/displayName";
import {
  PHONE_MAX_LENGTH,
  TELEGRAM_EXAMPLE,
  TELEGRAM_MAX_LENGTH,
  normaliseTelegram,
  phoneProblem,
  telegramProblem,
} from "@/lib/profile";

/**
 * The first thing a person sees after signing in for the first time: their name (the one we guessed, to keep
 * or change) and how to reach them. Shown in place of the page they asked for, which appears once it is
 * saved. Saving marks the step as done, so it is never asked again; everything here can be changed later on
 * the Profile page. Phone and Telegram are asked for, not demanded: someone with neither can carry on.
 *
 * It also stands in for the old "choose your name" page: a person whose name is still a guess (invited
 * without one) sees the same page, with a line that says where the suggestion came from.
 */
export function WelcomePage({ user }: { user: Me }) {
  const { signOut } = useAuth();
  const [name, setName] = useState(user.display_name);
  const [phone, setPhone] = useState(user.phone ?? "");
  const [telegram, setTelegram] = useState(user.telegram ?? "");
  const [problems, setProblems] = useState<Record<string, string | null>>({});

  const save = useApiMutation(
    (body: { display_name: string; phone: string; telegram: string }) =>
      call(api.PATCH("/api/v1/me/", { body: { ...body, profile_completed: true } })),
    { invalidate: [ME_KEY], toastError: false, success: "Welcome! Your profile is saved." },
  );
  const serverProblem = (field: string) =>
    save.error instanceof ApiError ? save.error.fields[field] : undefined;
  const shown = (field: string) => problems[field] || serverProblem(field) || undefined;
  const fieldsWithServerProblem = ["display_name", "phone", "telegram"].some((field) => serverProblem(field));

  return (
    <div className="grid min-h-screen place-items-center bg-sidebar px-4 py-10">
      <div className="w-full max-w-md overflow-hidden rounded-card border border-line-strong bg-surface shadow-xl">
        <div className="h-1.5 bg-accent" aria-hidden />
        <div className="p-8">
          <BrandBanner className="mx-auto w-full max-w-sm" />
          <h1 className="section-title mt-6">Welcome! Let’s finish your profile</h1>
          <p className="mt-2 text-ink-muted">
            Check your name and add a way to reach you, so the Union can get in touch if it needs to. You can
            change all of this later on your profile.
          </p>
          <form
            className="mt-6 space-y-4"
            noValidate
            onSubmit={(event: FormEvent) => {
              event.preventDefault();
              const handle = normaliseTelegram(telegram);
              setTelegram(handle);
              const found = {
                display_name: displayNameProblem(name),
                phone: phoneProblem(phone),
                telegram: telegramProblem(handle),
              };
              setProblems(found);
              if (!found.display_name && !found.phone && !found.telegram) {
                save.mutate({ display_name: name.trim(), phone: phone.trim(), telegram: handle });
              }
            }}
          >
            <Field
              label="Your name"
              required
              hint={
                user.display_name_confirmed === false
                  ? "We filled this in from your sign-in details. Keep it or change it."
                  : "The name people see on your loans and storage requests."
              }
              error={shown("display_name")}
            >
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                maxLength={DISPLAY_NAME_MAX_LENGTH}
                autoComplete="name"
                autoFocus
                required
              />
            </Field>
            <Field label="Phone number" hint="Optional." error={shown("phone")}>
              <Input
                type="tel"
                value={phone}
                onChange={(event) => setPhone(event.target.value)}
                maxLength={PHONE_MAX_LENGTH}
                autoComplete="tel"
              />
            </Field>
            <Field
              label="Telegram username"
              hint={`Optional. Starts with @, for example ${TELEGRAM_EXAMPLE}.`}
              error={shown("telegram")}
            >
              <Input
                value={telegram}
                onChange={(event) => setTelegram(event.target.value)}
                placeholder={TELEGRAM_EXAMPLE}
                maxLength={TELEGRAM_MAX_LENGTH + 30} // room for a pasted t.me link, which is shortened on save
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
              />
            </Field>
            <Field label="Email" hint="Your sign-in address.">
              <Input value={user.email} disabled />
            </Field>
            {!fieldsWithServerProblem && <ErrorNote error={save.error} />}
            <Button type="submit" className="w-full py-3" loading={save.isPending}>
              Save and continue
            </Button>
          </form>
          <p className="mt-4 text-center text-[13px] text-ink-muted">
            Not you?{" "}
            <button
              type="button"
              className="font-medium text-brand hover:underline"
              onClick={() => void signOut()}
            >
              Sign out
            </button>
          </p>
        </div>
      </div>
    </div>
  );
}
