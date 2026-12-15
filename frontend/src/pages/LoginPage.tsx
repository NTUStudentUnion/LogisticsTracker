import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { api, call } from "@/api/client";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { BrandBanner } from "@/components/BrandBanner";
import { Button, ErrorNote, Spinner, buttonClass, cn } from "@/components/ui";

const SIGN_IN_ERRORS: Record<string, string> = {
  not_invited:
    "This Microsoft account has not been invited yet. Ask the Operations Support Committee to add your email address.",
  inactive: "Your account has been deactivated. Please contact the Operations Support Committee.",
  account_mismatch:
    "This email address is already linked to a different Microsoft account. Please contact the Operations Support Committee.",
  no_email: "Microsoft did not share an email address with us, so we could not match you to an invitation.",
  wrong_tenant: "Please sign in with your NTU Microsoft account.",
  microsoft_denied: "Sign-in was cancelled. You can try again when you are ready.",
  microsoft_failed: "Microsoft sign-in did not complete. Please try again.",
  invalid_state: "That sign-in link has expired. Please start again.",
  session_expired: "Your sign-in took too long. Please start again.",
  microsoft_not_configured: "Microsoft sign-in has not been set up for this site yet.",
};

/** Only allow same-site paths as the post-sign-in destination (never an external address). */
function safeNext(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return "/";
  return value;
}

function csrfToken(): string {
  const match = document.cookie.split("; ").find((cookie) => cookie.startsWith("csrftoken="));
  return match ? decodeURIComponent(match.split("=")[1] ?? "") : "";
}

interface DevUser {
  id: number;
  email: string;
  display_name: string;
  role: string;
}

/** Development-only shortcut: pick an existing user instead of signing in with Microsoft. */
function DevSignIn({ next }: { next: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const users = useQuery({
    queryKey: ["dev-users"],
    queryFn: async () => {
      const response = await fetch("/api/auth/dev/users", { credentials: "same-origin" });
      if (!response.ok) throw new Error("Development sign-in is not available.");
      return (await response.json()) as DevUser[];
    },
  });

  const signIn = async (email: string) => {
    setError(null);
    const response = await fetch("/api/auth/dev/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      body: JSON.stringify({ email }),
    });
    if (!response.ok) {
      setError("Could not sign in as that user.");
      return;
    }
    await queryClient.invalidateQueries({ queryKey: ME_KEY });
    navigate(next, { replace: true });
  };

  return (
    <section aria-labelledby="dev-sign-in" className="mt-6 border-t border-line pt-5">
      <h2 id="dev-sign-in" className="text-[13px] font-semibold tracking-wide text-ink-muted uppercase">
        Development sign-in
      </h2>
      <p className="mt-1 text-[13px] text-ink-muted">Only available while the site runs in debug mode.</p>
      {users.isPending && <Spinner />}
      {users.isError && <ErrorNote className="mt-3" error={users.error} />}
      {error && <ErrorNote className="mt-3" error={error} />}
      <ul className="mt-3 space-y-2">
        {users.data?.map((user) => (
          <li key={user.id}>
            <Button
              variant="secondary"
              className="w-full justify-between"
              onClick={() => void signIn(user.email)}
            >
              <span className="truncate">{user.display_name}</span>
              <span className="text-xs text-ink-muted">{user.role}</span>
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function LoginPage() {
  const { user } = useAuth();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const errorCode = params.get("error");
  const config = useQuery({
    queryKey: ["auth-config"],
    queryFn: () => call(api.GET("/api/auth/config")),
  });

  if (user) return <Navigate to={next} replace />;

  const message = errorCode ? (SIGN_IN_ERRORS[errorCode] ?? "Sign-in failed. Please try again.") : null;

  return (
    <div className="grid min-h-screen place-items-center bg-sidebar px-4 py-10">
      {/* The card edge is `line-strong`, not `line`: in the dark theme the card (surface) is nearly the
          backdrop's colour, so the edge is what separates them and has to reach 3:1 (contrast.test.ts). */}
      <div className="w-full max-w-md overflow-hidden rounded-card border border-line-strong bg-surface shadow-xl">
        <div className="h-1.5 bg-accent" aria-hidden />
        <div className="p-8">
          {/* The lockup and the product's name as one banner (the colour lockup on a light card, the white
              one on a dark card; the files are never recoloured), which is the page's heading. */}
          <h1>
            <BrandBanner className="mx-auto w-full max-w-sm" />
          </h1>
          <p className="mt-5 text-center text-ink-muted">
            Loans, storage and equipment for the Operations Support Committee and every committee we support.
          </p>

          {message && <ErrorNote className="mt-5" error={message} />}

          <div className="mt-6">
            {config.isPending && <Spinner />}
            {config.isError && <ErrorNote error={config.error} />}
            {config.data?.microsoft_enabled && (
              <a
                href={`/api/auth/microsoft/login?next=${encodeURIComponent(next)}`}
                className={cn(buttonClass("primary"), "w-full py-3")}
              >
                Sign in with Microsoft
              </a>
            )}
            {config.data && !config.data.microsoft_enabled && !config.data.dev_login_enabled && (
              <ErrorNote error="Sign-in has not been configured. Ask the site administrator to set up Microsoft sign-in." />
            )}
          </div>

          <p className="mt-4 text-center text-xs text-ink-muted">
            Access is by invitation. If you cannot sign in, ask the Operations Support Committee to invite
            your email address.
          </p>

          {config.data?.dev_login_enabled && <DevSignIn next={next} />}
        </div>
      </div>
    </div>
  );
}
