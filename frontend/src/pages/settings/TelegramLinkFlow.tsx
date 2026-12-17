import { ExternalLink } from "lucide-react";
import { useEffect, useId, useReducer, useRef, useState, type FormEvent } from "react";
import { ApiError, api, call } from "@/api/client";
import { TELEGRAM_KEY, TELEGRAM_PREFERENCES_KEY, useApiMutation } from "@/api/hooks";
import type { TelegramLinked, TelegramStatus } from "@/api/types";
import { ME_KEY } from "@/auth/AuthContext";
import allowMessagesImage from "@/assets/telegram/allow-messages.png";
import { Button, ErrorNote, Field, Input, Modal, buttonClass } from "@/components/ui";
import {
  ALLOW_MESSAGES_STEP,
  CODE_LENGTH,
  CODE_LIFETIME_MINUTES,
  INITIAL_FLOW,
  atName,
  canLink,
  cleanCode,
  codeProblem,
  confirmCopy,
  expiresLabel,
  mustStartAgain,
  nextFlow,
  safeWebAddress,
  shapeCodeInput,
} from "@/lib/telegramLink";

/** Which control gets focus once the screen has changed (the one that had it is gone). */
type FocusTarget = "open" | "confirm" | "start";

/**
 * The ways to link a Telegram account, for someone who has not yet: Telegram login, or a code from the bot.
 *
 * A code is never enough to link. Typing one only asks the server which Telegram account it belongs to
 * (`verify`), and the person is then shown that account and must press *Link this account* (`confirm`), which
 * is the only call that links anything (see `canLink` in `lib/telegramLink.ts`). That step is what protects a
 * person from typing in a code somebody else made, which would link the other person's Telegram account to theirs.
 */
export function TelegramLinkFlow({
  status,
  onStart,
  onLinked,
}: {
  status: TelegramStatus;
  /** Called when the person begins a new attempt, so the card can clear a note about the last one. */
  onStart: () => void;
  onLinked: (result: TelegramLinked) => void;
}) {
  const confirmId = useId();
  const [flow, dispatch] = useReducer(nextFlow, INITIAL_FLOW);
  const [code, setCode] = useState("");
  const [codeNote, setCodeNote] = useState<string | null>(null);
  // The server said this code is finished (five wrong guesses, or nothing was checked): shown on the first step.
  const [ended, setEnded] = useState<string | null>(null);
  const [redirecting, setRedirecting] = useState(false);
  // The dialog that says to switch on Allow Messages, shown before the person is sent to Telegram.
  const [asking, setAsking] = useState(false);

  const startHeading = useRef<HTMLHeadingElement>(null);
  const confirmHeading = useRef<HTMLHeadingElement>(null);
  const openLink = useRef<HTMLAnchorElement>(null);
  const focusNext = useRef<FocusTarget | null>(null);
  // After a screen change the control that had focus is gone: put it where the person goes next.
  useEffect(() => {
    const target = focusNext.current;
    focusNext.current = null;
    if (target === "open") openLink.current?.focus();
    else if (target === "confirm") confirmHeading.current?.focus();
    else if (target === "start") startHeading.current?.focus();
  });

  // Coming back to the page with the back button can restore it as it was: the button must not stay stuck.
  useEffect(() => {
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) setRedirecting(false);
    };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);

  const startAgainOn = (error: unknown) => {
    if (error instanceof ApiError && mustStartAgain(error.code)) {
      dispatch({ type: "ended" });
      setCode("");
      setEnded(error.message);
      focusNext.current = "start";
    }
  };

  const oidc = useApiMutation(
    async () => {
      const { url } = await call(api.POST("/api/v1/me/telegram/oidc/"));
      const address = safeWebAddress(url);
      if (!address) {
        throw new Error(
          "Telegram login could not be started. Please try again, or link with a code instead.",
        );
      }
      return address;
    },
    {
      toastError: false,
      onSuccess: (address) => {
        setRedirecting(true);
        window.location.assign(address);
      },
    },
  );

  const verify = useApiMutation(
    (digits: string) => call(api.POST("/api/v1/me/telegram/link/verify/", { body: { code: digits } })),
    {
      toastError: false,
      onSuccess: (preview) => {
        setCode("");
        setCodeNote(null);
        dispatch({ type: "verified", username: preview.username });
        focusNext.current = "confirm";
      },
      onError: startAgainOn,
    },
  );

  const start = useApiMutation(
    async () => {
      const started = await call(api.POST("/api/v1/me/telegram/link/"));
      const deepLink = safeWebAddress(started.deep_link);
      if (!deepLink) {
        throw new Error(
          "The link to Telegram could not be made. Please try again, or send /link to the bot in Telegram instead.",
        );
      }
      return { deepLink, expiresAt: started.expires_at };
    },
    {
      toastError: false,
      onSuccess: ({ deepLink, expiresAt }) => {
        setEnded(null);
        verify.reset();
        dispatch({ type: "started", deepLink, expiresAt });
        focusNext.current = "open";
      },
    },
  );

  const confirm = useApiMutation(() => call(api.POST("/api/v1/me/telegram/link/confirm/")), {
    // The handle on the profile may have been filled in, and the notification choices now apply.
    invalidate: [TELEGRAM_KEY, ME_KEY, TELEGRAM_PREFERENCES_KEY],
    toastError: false,
    success: "Telegram linked.",
    onSuccess: onLinked,
    onError: startAgainOn,
  });

  const submitCode = (event: FormEvent) => {
    event.preventDefault();
    const problem = codeProblem(code);
    setCodeNote(problem);
    if (problem) return;
    setEnded(null);
    verify.mutate(cleanCode(code));
  };

  if (flow.step === "confirm") {
    const copy = confirmCopy(flow.username);
    return (
      <div role="group" aria-labelledby={confirmId} className="space-y-3 p-5">
        <h3 id={confirmId} ref={confirmHeading} tabIndex={-1} className="font-medium">
          {copy.title}
        </h3>
        <p>{copy.body}</p>
        <p className="text-[13px] text-ink-muted">{copy.caution}</p>
        <ErrorNote error={confirm.error} />
        <div className="flex flex-wrap gap-2">
          <Button
            loading={confirm.isPending}
            onClick={() => {
              if (canLink(flow)) confirm.mutate();
            }}
          >
            Link this account
          </Button>
          <Button
            variant="secondary"
            disabled={confirm.isPending}
            onClick={() => {
              confirm.reset();
              dispatch({ type: "cancelled" });
              focusNext.current = "start";
            }}
          >
            Cancel
          </Button>
        </div>
      </div>
    );
  }

  const started = flow.started;
  const form = (
    <CodeForm
      code={code}
      note={codeNote}
      loading={verify.isPending}
      error={ended ? null : verify.error}
      onChange={(next) => {
        setCode(next);
        setCodeNote(null);
      }}
      onSubmit={submitCode}
    />
  );

  return (
    <div className="space-y-5 p-5">
      <h3 ref={startHeading} tabIndex={-1} className="font-medium">
        Link your Telegram account
      </h3>
      <ErrorNote error={ended} />

      {status.oidc_available && (
        <div className="space-y-2">
          <Button onClick={() => setAsking(true)}>Log in with Telegram</Button>
          <p className="text-[13px] text-ink-muted">
            You go to Telegram to say yes, then come straight back here.
          </p>
        </div>
      )}
      {asking && (
        <Modal
          open
          onOpenChange={(open) => {
            // Not while the request is on its way: the person is already being taken to Telegram.
            if (open || oidc.isPending || redirecting) return;
            oidc.reset();
            setAsking(false);
          }}
          title={ALLOW_MESSAGES_STEP.title}
          description={ALLOW_MESSAGES_STEP.intro}
          footer={
            <>
              <Button
                variant="secondary"
                disabled={oidc.isPending || redirecting}
                onClick={() => {
                  oidc.reset();
                  setAsking(false);
                }}
              >
                Cancel
              </Button>
              <Button
                loading={oidc.isPending || redirecting}
                onClick={() => {
                  onStart();
                  setEnded(null);
                  oidc.mutate();
                }}
              >
                {ALLOW_MESSAGES_STEP.proceed}
              </Button>
            </>
          }
        >
          <figure className="space-y-2">
            <div className="rounded-lg border border-line-strong bg-surface-sunken p-2">
              <img
                src={allowMessagesImage}
                alt={ALLOW_MESSAGES_STEP.alt}
                className="mx-auto h-auto w-full max-w-md rounded-md"
              />
            </div>
            <figcaption className="text-[13px] text-ink-muted">{ALLOW_MESSAGES_STEP.caption}</figcaption>
          </figure>
          <p className="text-[13px] text-ink-muted">{ALLOW_MESSAGES_STEP.why}</p>
          <ErrorNote error={oidc.error} />
          <p role="status" className="text-[13px] text-ink-muted">
            {redirecting ? "Taking you to Telegram…" : ""}
          </p>
        </Modal>
      )}

      <div className="space-y-3">
        <p className="font-medium">
          {status.oidc_available ? "Or use a code from the bot" : "Use a code from the bot"}
        </p>
        {started ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <a
                ref={openLink}
                href={started.deepLink}
                target="_blank"
                rel="noreferrer"
                className={buttonClass("primary", "md")}
              >
                Open Telegram
                <ExternalLink className="size-4" aria-hidden />
                <span className="sr-only"> (opens in a new tab)</span>
              </a>
              <Button
                variant="ghost"
                size="sm"
                loading={start.isPending}
                onClick={() => {
                  onStart();
                  start.mutate();
                }}
              >
                Get a new link
              </Button>
            </div>
            <p className="text-[13px] text-ink-muted">
              Press <strong className="font-medium">Start</strong> in Telegram, and the bot sends you a code
              of {CODE_LENGTH} digits. Type it below. The link and the code work for {CODE_LIFETIME_MINUTES}{" "}
              minutes{expiresLabel(started.expiresAt) && ` (${expiresLabel(started.expiresAt)})`}. You can
              also send <code className="font-mono">/link</code> to{" "}
              <span className="font-medium">{atName(status.bot_username)}</span> in Telegram and type the code
              it gives you.
            </p>
            {form}
          </>
        ) : (
          <>
            <div className="space-y-2">
              <Button
                variant={status.oidc_available ? "secondary" : "primary"}
                loading={start.isPending}
                onClick={() => {
                  onStart();
                  start.mutate();
                }}
              >
                Open the bot to get a code
              </Button>
              <p className="text-[13px] text-ink-muted">
                You get a link to open in Telegram. Press Start there and the bot sends you a code to type
                here.
              </p>
              <ErrorNote error={start.error} />
            </div>
            <details className="group rounded-lg border border-line">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-2 p-3 marker:hidden">
                <span className="font-medium">I already have a code</span>
                <span className="text-[13px] text-ink-muted">
                  <span className="group-open:hidden">Show</span>
                  <span className="hidden group-open:inline">Hide</span>
                </span>
              </summary>
              <div className="space-y-3 px-3 pb-3">
                <p className="text-[13px] text-ink-muted">
                  For example from sending <code className="font-mono">/link</code> to{" "}
                  <span className="font-medium">{atName(status.bot_username)}</span> in Telegram.
                </p>
                {form}
              </div>
            </details>
          </>
        )}
      </div>
    </div>
  );
}

/** The code box: eight digits, grouped as they are typed, and the button that asks which account it belongs to. */
function CodeForm({
  code,
  note,
  loading,
  error,
  onChange,
  onSubmit,
}: {
  code: string;
  note: string | null;
  loading: boolean;
  error: unknown;
  onChange: (code: string) => void;
  onSubmit: (event: FormEvent) => void;
}) {
  const hintId = useId();
  return (
    <form className="space-y-3" noValidate onSubmit={onSubmit}>
      <Field
        label="Code from the bot"
        hint={`${CODE_LENGTH} digits. Spaces and dashes are fine.`}
        error={note ?? undefined}
      >
        <Input
          value={code}
          onChange={(event) => {
            // Group the digits and keep the cursor where the person was typing.
            const input = event.currentTarget;
            const shaped = shapeCodeInput(input.value, input.selectionStart ?? input.value.length);
            if (shaped.value !== input.value) {
              input.value = shaped.value;
              input.setSelectionRange(shaped.caret, shaped.caret);
            }
            onChange(shaped.value);
          }}
          inputMode="numeric"
          autoComplete="one-time-code"
          autoCapitalize="none"
          spellCheck={false}
          placeholder="1234 5678"
          aria-describedby={hintId}
          className="max-w-48 font-mono tracking-widest"
        />
      </Field>
      <p id={hintId} className="text-[13px] text-ink-muted">
        Never give this code to anyone else, and never enter one that someone else sent you.
      </p>
      <ErrorNote error={error} />
      <Button type="submit" loading={loading}>
        Check code
      </Button>
    </form>
  );
}
