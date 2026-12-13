import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api, call } from "@/api/client";
import { useApiMutation } from "@/api/hooks";
import type { AccessKeyScope } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { AccessScopeChoice } from "@/components/AccessScopeChoice";
import { Logo } from "@/components/Logo";
import { Button, ErrorNote, Notice, Spinner } from "@/components/ui";
import { DEFAULT_SCOPE, scopeLabel } from "@/lib/accessKeys";
import { authorizeParams, destinationLabel, endsOn } from "@/lib/assistantAccess";

/** Where this screen's answer takes the browser: back to the assistant (a web address, or an app's own). */
function leaveFor(url: string) {
  window.location.assign(url);
}

/**
 * The consent screen of "sign an assistant in" (OAuth). An assistant, such as a Claude connector, sends the
 * person's browser here with its request in the address. The server checks the request (`GET`), this page
 * says who is asking and where the answer goes, the person chooses what it may do, and the answer (`POST`)
 * is the address to send the browser back to, carrying a one-off code.
 *
 * Read only is always the choice that is selected first, even for an assistant that asked to make changes:
 * what it may do is the person's decision, not the assistant's. The page is outside the app's shell on
 * purpose (it is a decision about one thing, with nothing else to click), and a signed-out visitor is sent
 * to sign in and then back here with the request intact.
 */
export function ConsentPage() {
  const [search] = useSearchParams();
  const params = authorizeParams(search);
  const { user } = useAuth();
  const [scope, setScope] = useState<AccessKeyScope>(DEFAULT_SCOPE);
  const [leaving, setLeaving] = useState<"allow" | "deny" | null>(null);

  const request = useQuery({
    queryKey: ["oauth-authorization", search.toString()],
    queryFn: () => call(api.GET("/api/v1/oauth/authorization/", { params: { query: params } })),
    retry: false,
    // A decision page: no background refetching, and nothing kept once it is closed.
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });

  const answer = useApiMutation(
    async (decision: "allow" | "deny") => {
      const result = await call(
        api.POST("/api/v1/oauth/authorization/", {
          body: { ...params, decision, scope_choice: decision === "allow" ? scope : undefined },
        }),
      );
      setLeaving(decision);
      leaveFor(result.redirect_url);
      return decision;
    },
    { toastError: false },
  );

  return (
    <div className="grid min-h-screen place-items-center bg-sidebar px-4 py-10">
      {/* The card edge is `line-strong`, as on the sign-in page: against the sidebar-blue backdrop it is
          what separates the card in the dark theme. */}
      <main className="w-full max-w-lg overflow-hidden rounded-card border border-line-strong bg-surface shadow-xl">
        <div className="h-1.5 bg-accent" aria-hidden />
        <div className="space-y-5 p-6 sm:p-8">
          <Logo lockup={1} on="surface" alt="NTU Students' Union" className="mx-auto h-16 w-auto" />

          {request.isPending && <Spinner label="Checking the request" />}

          {request.isError && <CannotContinue error={request.error} />}

          {request.data && (
            <>
              <div>
                <h1 className="page-title text-center">Connect {request.data.client.name}?</h1>
                <p className="mt-2 text-center text-ink-muted">
                  It will be able to use the Store Room Logistics tracker as you
                  {user ? (
                    <>
                      , <strong className="font-medium text-ink">{user.display_name}</strong>
                    </>
                  ) : null}
                  .
                </p>
              </div>

              <dl className="grid gap-x-6 gap-y-3 rounded-lg border border-line bg-surface-sunken p-4 text-[13px] sm:grid-cols-2">
                <div>
                  <dt className="text-xs font-semibold tracking-wide text-ink-muted uppercase">
                    Signed in as
                  </dt>
                  <dd className="mt-0.5 break-words">{user?.email}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold tracking-wide text-ink-muted uppercase">
                    You will be sent back to
                  </dt>
                  <dd className="mt-0.5 break-words">{destinationLabel(request.data)}</dd>
                </div>
                <div className="sm:col-span-2">
                  <dt className="text-xs font-semibold tracking-wide text-ink-muted uppercase">Lasts</dt>
                  <dd className="mt-0.5">
                    Until {endsOn(request.data.lasts_days)}, or until you disconnect it on your profile page.
                  </dd>
                </div>
              </dl>

              {request.data.replaces_existing && (
                <Notice tone="warning">
                  <p>This assistant is already connected. Allowing it again replaces the old connection.</p>
                </Notice>
              )}
              {!request.data.replaces_existing &&
                request.data.other_connections >= request.data.max_connections && (
                  <Notice tone="alert" role="alert">
                    <p>
                      You already have {request.data.max_connections} assistants connected, which is the most
                      allowed. Disconnect one on your profile page, then start again from the assistant.
                    </p>
                  </Notice>
                )}

              {request.data.asked_to_act && (
                <p className="text-[13px] text-ink-muted">
                  This assistant asked to make changes as well as look things up. What it may do is your
                  choice.
                </p>
              )}

              <AccessScopeChoice
                value={scope}
                onChange={setScope}
                name="connection-scope"
                subject="connection"
              />

              <ErrorNote error={answer.error} />

              <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-4">
                <Button
                  variant="secondary"
                  disabled={answer.isPending || leaving !== null}
                  onClick={() => answer.mutate("deny")}
                >
                  Cancel
                </Button>
                <Button
                  loading={answer.isPending && answer.variables === "allow"}
                  disabled={
                    leaving !== null ||
                    answer.isPending ||
                    (!request.data.replaces_existing &&
                      request.data.other_connections >= request.data.max_connections)
                  }
                  onClick={() => answer.mutate("allow")}
                >
                  Allow {scopeLabel(scope).toLowerCase()}
                </Button>
              </div>

              <p role="status" className="text-center text-[13px] text-ink-muted">
                {leaving === "allow" && `Taking you back to ${request.data.client.name}…`}
                {leaving === "deny" && "Telling the assistant you said no…"}
              </p>
            </>
          )}
        </div>
      </main>
    </div>
  );
}

/**
 * The request cannot go ahead. If the assistant itself can be told (the server sends `return_url` only once
 * it knows the assistant and its address are genuine), a button tells it; otherwise the person is told what
 * to do, and nothing is sent anywhere.
 */
function CannotContinue({ error }: { error: unknown }) {
  const returnUrl =
    error instanceof ApiError && typeof error.body?.return_url === "string" ? error.body.return_url : null;
  return (
    <div className="space-y-4">
      <h1 className="page-title text-center">This request cannot go ahead</h1>
      <ErrorNote error={error} />
      {returnUrl ? (
        <div className="flex justify-center">
          <Button onClick={() => leaveFor(returnUrl)}>Go back to the assistant</Button>
        </div>
      ) : (
        <p className="text-center text-[13px] text-ink-muted">
          Nothing has been connected. Start again from the assistant, or{" "}
          <Link to="/" className="font-medium text-brand hover:underline">
            go to the dashboard
          </Link>
          .
        </p>
      )}
    </div>
  );
}
