import { useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { Me } from "@/api/types";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { BrandBanner } from "@/components/BrandBanner";
import { Button, ErrorNote, Field, Input } from "@/components/ui";
import { DISPLAY_NAME_MAX_LENGTH, displayNameProblem } from "@/lib/displayName";

/**
 * The first thing a person sees after their first sign-in when they were invited without a name: the name
 * guessed for them (from Microsoft, else from their email), to keep or change. Saving it marks it as chosen,
 * so it is never asked again; it can still be changed on the Profile page. Shown in place of the page they
 * asked for, which appears once the name is saved.
 */
export function ChooseNamePage({ user }: { user: Me }) {
  const { signOut } = useAuth();
  const [name, setName] = useState(user.display_name);
  const [problem, setProblem] = useState<string | null>(null);

  const save = useApiMutation(() => call(api.PATCH("/api/v1/me/", { body: { display_name: name.trim() } })), {
    invalidate: [ME_KEY],
    toastError: false,
    success: "Name saved.",
  });
  const serverProblem = save.error instanceof ApiError ? save.error.fields.display_name : undefined;

  return (
    <div className="grid min-h-screen place-items-center bg-sidebar px-4 py-10">
      <div className="w-full max-w-md overflow-hidden rounded-card border border-line-strong bg-surface shadow-xl">
        <div className="h-1.5 bg-accent" aria-hidden />
        <div className="p-8">
          <BrandBanner className="mx-auto w-full max-w-sm" />
          <h1 className="section-title mt-6">Welcome! What should we call you?</h1>
          <p className="mt-2 text-ink-muted">
            This is the name people see on your loans and storage requests. We have suggested one; keep it or
            change it. You can change it later on your profile.
          </p>
          <form
            className="mt-6 space-y-4"
            onSubmit={(event: FormEvent) => {
              event.preventDefault();
              const found = displayNameProblem(name);
              setProblem(found);
              if (!found) save.mutate();
            }}
          >
            <Field label="Your name" required error={problem ?? serverProblem}>
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                maxLength={DISPLAY_NAME_MAX_LENGTH}
                autoComplete="name"
                autoFocus
                required
              />
            </Field>
            <Field label="Email" hint="Your sign-in address.">
              <Input value={user.email} disabled />
            </Field>
            {!serverProblem && <ErrorNote error={save.error} />}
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
