import { useQueryClient } from "@tanstack/react-query";
import { CircleCheck, ExternalLink } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, call } from "@/api/client";
import { TELEGRAM_KEY, TELEGRAM_PREFERENCES_KEY, useApiMutation, useTelegramStatus } from "@/api/hooks";
import type { TelegramAccess, TelegramAccount, TelegramLinked, TelegramStatus } from "@/api/types";
import { ME_KEY, useAuth } from "@/auth/AuthContext";
import { Badge, Button, Card, ConfirmDialog, ErrorNote, Notice, cn, useToast } from "@/components/ui";
import { CHANGING_PERMISSIONS } from "@/lib/assistantAccess";
import {
  ACCESS_CHOICES,
  DEFAULT_ACCESS,
  atName,
  botAddress,
  handleChoiceCopy,
  handleChosenMessage,
  handleLine,
  linkedHandleNote,
  linkedSummary,
  readReturn,
  returnNotice,
  withoutReturn,
  type ReturnNotice,
} from "@/lib/telegramLink";
import { useFocusRescue } from "./focus";
import { TelegramLinkFlow } from "./TelegramLinkFlow";

/**
 * The Profile page's Telegram tab: link a Telegram account so the bot can work as you and message you, choose
 * what it may do, and unlink. Anyone signed in may use it; there is no permission to hold. It is not drawn at
 * all when the site has Telegram switched off and the person has nothing linked.
 *
 * It also handles the way back from "Log in with Telegram": the server sends the browser to
 * `/settings/profile?telegram=linked` (or `mismatch`, or `error` and a `reason`); the card says what happened,
 * then takes those parameters out of the address so a reload does not say it again.
 */
export function TelegramCard() {
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const status = useTelegramStatus();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [notice, setNotice] = useState<ReturnNotice | null>(null);
  // Linking has just left the profile's handle and the account's username different: ask which to use.
  const [choosing, setChoosing] = useState(false);
  const [unlinking, setUnlinking] = useState(false);
  // The button that opened a dialog, or the one that was pressed to link, is gone afterwards: the heading catches focus.
  const rescueFocus = useFocusRescue(heading, unlinking);
  const handledReturn = useRef<string | null>(null);

  const data = status.data;
  const visible = data ? data.available || data.linked : false;
  // Coming back from Telegram login. The page was loaded afresh by the redirect, so the status read above is
  // already the new one (and so is the profile): there is nothing to refetch, only to say and to tidy the address.
  useEffect(() => {
    if (!data) return;
    const returned = readReturn(searchParams);
    if (!returned) {
      handledReturn.current = null;
      return;
    }
    const key = searchParams.toString();
    if (handledReturn.current === key) return; // StrictMode runs this twice
    handledReturn.current = key;
    const tidied = withoutReturn(searchParams);
    // The return opened the Telegram tab by itself: keep it open now the parameters that did so are gone.
    if (visible) tidied.set("section", "telegram");
    setSearchParams(tidied, { replace: true });
    const told = returnNotice(returned, data.linked);
    if (!told) return;
    if (returned.outcome === "mismatch" && data.handle_state === "mismatch") setChoosing(true);
    if (visible) {
      setNotice(told);
      heading.current?.focus();
    } else if (told.tone === "error") {
      toast.error(told.text); // the card is not drawn, so there is nowhere else to say it
    }
  }, [data, visible, searchParams, setSearchParams, toast]);

  const unlink = useApiMutation(() => call(api.DELETE("/api/v1/me/telegram/")), {
    invalidate: [TELEGRAM_KEY, TELEGRAM_PREFERENCES_KEY],
    toastError: false,
    success: "Telegram unlinked.",
    onSuccess: () => {
      setUnlinking(false);
      setNotice(null);
      setChoosing(false);
      rescueFocus();
    },
  });

  if (status.isPending || !data) {
    if (!status.isError) return null; // most sites do not use Telegram: do not flash a card for it
    return (
      <Card className="space-y-2">
        <h2 className="section-title">Telegram</h2>
        <ErrorNote error={status.error} />
        <Button
          variant="secondary"
          size="sm"
          onClick={() => void queryClient.invalidateQueries({ queryKey: TELEGRAM_KEY })}
        >
          Try again
        </Button>
      </Card>
    );
  }
  if (!visible) return null;

  const account = data.account;
  const linked = data.linked && account;
  return (
    <Card padded={false}>
      <section aria-labelledby={headingId} className="divide-y divide-line">
        <div className="p-5">
          {linked ? (
            <LinkedAccount
              headingId={headingId}
              headingRef={heading}
              status={data}
              account={account}
              choosing={choosing}
              onChose={() => setChoosing(false)}
              onUnlink={() => {
                unlink.reset();
                setUnlinking(true);
              }}
            />
          ) : (
            <div className="space-y-2">
              <h2 id={headingId} ref={heading} tabIndex={-1} className="section-title">
                Telegram
              </h2>
              <p>
                Link your account to look things up, act and get reminders from Telegram. The bot only looks
                things up until you choose “Read and act”.
              </p>
            </div>
          )}
          {/* Always on the page, so a screen reader announces a note when it appears. */}
          <div role="status" className="[&>*]:mt-3">
            {notice && <ReturnNote notice={notice} />}
          </div>
        </div>

        {linked ? (
          <AccessChoice account={account} />
        ) : (
          <TelegramLinkFlow
            status={data}
            onStart={() => setNotice(null)}
            onLinked={(result: TelegramLinked) => {
              const note = linkedHandleNote(result.handle, result.status.handle);
              setNotice(note ? { tone: "success", text: note } : null);
              setChoosing(result.handle === "mismatch");
              rescueFocus();
            }}
          />
        )}

        <Footnote>
          Changes it makes are recorded under your name, marked “via Telegram”. Messages to and from the bot
          travel through Telegram.
          {linked && (
            <>
              {" "}
              Reminders arrive there too:{" "}
              <Link to="/settings/notifications" className="font-medium text-brand underline">
                choose which
              </Link>
              .
            </>
          )}
        </Footnote>
      </section>

      {unlinking && (
        <ConfirmDialog
          title="Unlink Telegram"
          description={`The bot stops answering ${
            account?.username ? atName(account.username) : "that Telegram account"
          } straight away, and you stop getting notifications there. You can link it again whenever you like.`}
          confirmLabel="Unlink Telegram"
          cancelLabel="Keep it linked"
          loading={unlink.isPending}
          error={unlink.error}
          onConfirm={() => unlink.mutate()}
          onClose={() => {
            unlink.reset();
            setUnlinking(false);
            rescueFocus();
          }}
        />
      )}
    </Card>
  );
}

function ReturnNote({ notice }: { notice: ReturnNotice }) {
  if (notice.tone === "error") return <ErrorNote error={notice.text} />;
  return (
    <p className="flex items-start gap-2 text-sm">
      <CircleCheck className="mt-0.5 size-4 shrink-0 text-brand" aria-hidden />
      <span>{notice.text}</span>
    </p>
  );
}

function Footnote({ children }: { children: ReactNode }) {
  return <p className="px-5 py-4 text-sm text-ink-muted">{children}</p>;
}

/** A linked account: who it is, anything that needs attention about it, and unlinking. */
function LinkedAccount({
  headingId,
  headingRef,
  status,
  account,
  choosing,
  onChose,
  onUnlink,
}: {
  headingId: string;
  headingRef: RefObject<HTMLHeadingElement | null>;
  status: TelegramStatus;
  account: TelegramAccount;
  choosing: boolean;
  onChose: () => void;
  onUnlink: () => void;
}) {
  const verified = status.handle_state === "verified";
  const mismatch = status.handle_state === "mismatch";
  // A verified handle is already said by the badge.
  const line = verified ? null : handleLine(status.handle_state, status.handle, account.username);
  const bot = botAddress(status.bot_username);
  const toast = useToast();

  const chooseHandle = useApiMutation(
    (choice: "telegram" | "keep") => call(api.POST("/api/v1/me/telegram/handle/", { body: { choice } })),
    {
      // The profile's handle box reads the signed-in person, so refresh that too.
      invalidate: [TELEGRAM_KEY, ME_KEY],
      toastError: false,
      onSuccess: (_status, choice) => {
        onChose();
        toast.success(handleChosenMessage(choice, status.handle, account.username));
      },
    },
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <h2 id={headingId} ref={headingRef} tabIndex={-1} className="section-title">
            Linked account
          </h2>
          <p className="mt-1 flex flex-wrap items-center gap-2">
            <span className={cn("text-lg font-medium break-all", !account.username && "text-ink-muted")}>
              {account.username ? atName(account.username) : "No username"}
            </span>
            {verified && <Badge tone="teal">Verified</Badge>}
          </p>
          <p className="text-sm text-ink-muted">{linkedSummary(account)}</p>
        </div>
        <Button variant="secondary" size="sm" onClick={onUnlink}>
          Unlink Telegram
        </Button>
      </div>

      {!status.available && (
        <Notice tone="warning">
          The Telegram bot is switched off for now, so it will not answer or send anything until it is back
          on.
        </Notice>
      )}
      {!account.can_message && (
        <Notice tone="warning">
          The bot can’t message you yet. Open the bot in Telegram and press Start.
          {bot && (
            <>
              {" "}
              <a
                href={bot}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-medium underline"
              >
                Open the bot
                <ExternalLink className="size-3.5" aria-hidden />
                <span className="sr-only"> (opens in a new tab)</span>
              </a>
            </>
          )}
        </Notice>
      )}

      {mismatch && choosing ? (
        <HandleChoice
          handle={status.handle}
          username={account.username}
          loading={chooseHandle.isPending}
          variables={chooseHandle.variables}
          error={chooseHandle.error}
          onChoose={(choice) => chooseHandle.mutate(choice)}
        />
      ) : (
        line && (
          <div className="space-y-2">
            <p className="text-sm text-ink-muted">{line}</p>
            {mismatch && (
              <>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={chooseHandle.isPending}
                  onClick={() => chooseHandle.mutate("telegram")}
                >
                  Use {atName(account.username)}
                </Button>
                <ErrorNote error={chooseHandle.error} />
              </>
            )}
          </div>
        )
      )}
    </div>
  );
}

/** Right after linking, when the handle on the profile and the account's username differ: which should we use? */
function HandleChoice({
  handle,
  username,
  loading,
  variables,
  error,
  onChoose,
}: {
  handle: string;
  username: string;
  loading: boolean;
  variables: "telegram" | "keep" | undefined;
  error: unknown;
  onChoose: (choice: "telegram" | "keep") => void;
}) {
  const copy = handleChoiceCopy(handle, username);
  return (
    <Notice tone="warning" title="Check your Telegram handle">
      <p>{copy.question}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          loading={loading && variables === "telegram"}
          disabled={loading}
          onClick={() => onChoose("telegram")}
        >
          {copy.useLabel}
        </Button>
        <Button
          variant="secondary"
          loading={loading && variables === "keep"}
          disabled={loading}
          onClick={() => onChoose("keep")}
        >
          {copy.keepLabel}
        </Button>
      </div>
      <p className="mt-2 text-sm">{copy.keepNote}</p>
      {error ? <ErrorNote error={error} className="mt-3" /> : null}
    </Notice>
  );
}

/** Read only, or read and act: the person's own choice, saved as soon as it is made. */
function AccessChoice({ account }: { account: TelegramAccount }) {
  const { canAny } = useAuth();
  const toast = useToast();
  const canChange = canAny(...CHANGING_PERMISSIONS);

  const save = useApiMutation(
    (access: TelegramAccess) => call(api.PATCH("/api/v1/me/telegram/", { body: { access } })),
    {
      invalidate: [TELEGRAM_KEY],
      onSuccess: (_status, access) =>
        toast.success(
          access === "read_write"
            ? "The bot can now make changes for you, after you confirm each one."
            : "The bot can now only look things up.",
        ),
    },
  );
  // What the radios show while a change is on its way, so the choice does not flick back and forth.
  const shown: TelegramAccess = save.isPending && save.variables ? save.variables : account.access;

  return (
    <div className="p-5">
      <fieldset>
        <legend className="mb-2 font-medium">What the bot may do</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {ACCESS_CHOICES.map((choice) => (
            <label
              key={choice.value}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-lg border border-line-strong bg-surface p-3",
                "hover:bg-surface-hover has-[:checked]:border-brand has-[:checked]:bg-surface-hover",
              )}
            >
              <input
                type="radio"
                name="telegram-access"
                value={choice.value}
                checked={shown === choice.value}
                onChange={() => {
                  if (!save.isPending && choice.value !== account.access) save.mutate(choice.value);
                }}
                className="mt-1 size-4 shrink-0 accent-brand"
              />
              <span className="min-w-0">
                <span className="font-medium">{choice.label}</span>
                {choice.value === DEFAULT_ACCESS && (
                  <span className="ml-2 text-xs font-normal text-ink-muted">Default</span>
                )}
                <span className="mt-0.5 block text-sm text-ink-muted">{choice.description}</span>
              </span>
            </label>
          ))}
        </div>
        {/* Always on the page, so a screen reader announces the warning when it appears as the choice changes. */}
        <div role="status">
          {shown === "read_write" && (
            <Notice tone="warning" title="Think before you choose this" className="mt-3">
              <p>
                Changes you confirm in Telegram are real: requests are sent, and people are emailed under the
                Operations Support Committee’s name.
                {!canChange &&
                  " Your role cannot change anything in the tracker, so the bot could not either."}
              </p>
              <p className="mt-2">
                Names and notes in the tracker were typed by other people. Read each confirmation before you
                tap it.
              </p>
            </Notice>
          )}
        </div>
      </fieldset>
    </div>
  );
}
