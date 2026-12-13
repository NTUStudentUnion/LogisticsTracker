import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, call } from "@/api/client";
import { ACCESS_KEYS_KEY, useAccessKeys, useApiMutation } from "@/api/hooks";
import type { AccessKey, AccessKeyScope, AccessKeyStatus } from "@/api/types";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  ErrorNote,
  Spinner,
  cn,
  type Tone,
} from "@/components/ui";
import {
  LAST_USED_NOTE,
  MAX_ACTIVE_KEYS,
  atKeyLimit,
  displayPrefix,
  keyFacts,
  keyStatus,
  scopeLabel,
  statusLabel,
} from "@/lib/accessKeys";
import { CreateKeyDialog } from "./CreateKeyDialog";

const STATUS_TONE: Record<AccessKeyStatus, Tone> = { active: "teal", expired: "yellow", revoked: "neutral" };
const SCOPE_TONE: Record<AccessKeyScope, Tone> = { read: "neutral", read_write: "blue" };

/** The current time, refreshed every minute, so a key that runs out while the page is open shows as expired. */
function useNow(intervalMs = 60_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
}

/**
 * The person's AI assistant access keys: what they are, the list, and making and revoking them. A key acts
 * as its owner (their role, their committees), so the words here say that plainly. Anyone signed in may
 * have keys; there is no permission to hold.
 */
export function AccessKeysCard() {
  const headingId = useId();
  const keys = useAccessKeys();
  const now = useNow();
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<AccessKey | null>(null);

  // A dialog hands focus back to the button that opened it. Two of those buttons can be gone by then: a
  // revoked key has no Revoke button, and once ten keys are active "Create key" is switched off (a disabled
  // button cannot hold focus). Focus would fall to the top of the page, so the heading catches it instead.
  const heading = useRef<HTMLHeadingElement>(null);
  const [checkFocus, setCheckFocus] = useState(false);
  useEffect(() => {
    if (!checkFocus || creating || revoking) return;
    // After the dialog's own focus handling, which runs in a timer of its own.
    const timer = window.setTimeout(() => {
      if (focusIsLost()) heading.current?.focus();
      setCheckFocus(false);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [checkFocus, creating, revoking]);

  const revoke = useApiMutation(
    (key: AccessKey) => call(api.DELETE("/api/v1/me/tokens/{id}/", { params: { path: { id: key.id } } })),
    {
      invalidate: [ACCESS_KEYS_KEY],
      toastError: false,
      success: "Key revoked.",
      onSuccess: () => {
        setRevoking(null);
        setCheckFocus(true);
      },
    },
  );

  const atLimit = keys.data ? atKeyLimit(keys.data, now) : false;

  return (
    <Card padded={false}>
      <section aria-labelledby={headingId}>
        <div className="space-y-3 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <h2 id={headingId} ref={heading} tabIndex={-1} className="section-title">
              AI assistant access
            </h2>
            <Button onClick={() => setCreating(true)} disabled={keys.isPending || atLimit}>
              Create key
            </Button>
          </div>
          <p>
            An AI assistant, such as Claude Code or an editor that supports connectors, can look things up in
            the tracker for you and, if you allow it, make requests for you. It uses an access key that you
            make here.
          </p>
          <ul className="list-disc space-y-1 pl-5 text-[13px] text-ink-muted">
            <li>
              <strong className="font-medium text-ink">A key acts as you.</strong> It can do no more than your
              role allows and sees only what you can see. Every change it makes is recorded under your name,
              marked “via MCP”. What it only looks at is not recorded.
            </li>
            <li>
              What it looks up, including other people’s names, emails and phone numbers that your role can
              see, is sent to the AI service you use it with.
            </li>
            <li>
              It stops working if you are deactivated or lose a permission, and you can revoke it at any time.
            </li>
            <li>
              Assistants connect with the key itself, not by signing in. An assistant that can only connect by
              signing in, as some hosted connectors do, cannot use this.
            </li>
          </ul>
          {atLimit && (
            <p className="text-[13px] text-ink-muted">
              You have {MAX_ACTIVE_KEYS} active keys, which is the most allowed. Revoke one to make another.
            </p>
          )}
        </div>

        {keys.isPending && <Spinner label="Loading your keys" />}
        {keys.isError && (
          <div className="px-5 pb-5">
            <ErrorNote error={keys.error} />
          </div>
        )}
        {keys.data && keys.data.length === 0 && (
          <div className="border-t border-line">
            <EmptyState title="No access keys yet">
              Make one when you want to connect an assistant. It is read only unless you choose otherwise.
            </EmptyState>
          </div>
        )}
        {keys.data && keys.data.length > 0 && (
          <>
            <ul aria-label="Your access keys" className="divide-y divide-line border-t border-line">
              {keys.data.map((key) => (
                <KeyRow key={key.id} accessKey={key} now={now} onRevoke={() => setRevoking(key)} />
              ))}
            </ul>
            <p className="border-t border-line px-5 py-3 text-[13px] text-ink-muted">{LAST_USED_NOTE}</p>
          </>
        )}
      </section>

      {creating && (
        <CreateKeyDialog
          onClose={() => {
            setCreating(false);
            setCheckFocus(true);
          }}
        />
      )}
      {revoking && (
        <ConfirmDialog
          title="Revoke this key"
          description={`Any assistant using “${revoking.name}” stops working straight away. This cannot be undone, but you can make a new key whenever you like.`}
          confirmLabel="Revoke key"
          loading={revoke.isPending}
          error={revoke.error}
          onConfirm={() => revoke.mutate(revoking)}
          onClose={() => {
            revoke.reset();
            setRevoking(null);
          }}
        />
      )}
    </Card>
  );
}

/** True when nothing useful has focus: the page body, or a button that has been switched off. */
function focusIsLost(): boolean {
  const active = document.activeElement;
  if (!active || active === document.body || active === document.documentElement) return true;
  return active instanceof HTMLButtonElement && active.disabled;
}

function KeyRow({
  accessKey: key,
  now,
  onRevoke,
}: {
  accessKey: AccessKey;
  now: Date;
  onRevoke: () => void;
}) {
  const status = keyStatus(key, now);
  const facts = keyFacts(key);
  return (
    <li className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium break-words">{key.name}</span>
          <Badge tone={SCOPE_TONE[key.scope]}>{scopeLabel(key.scope)}</Badge>
          <Badge tone={STATUS_TONE[status]}>{statusLabel(status)}</Badge>
        </div>
        <p className="font-mono text-[13px] text-ink-muted">{displayPrefix(key.prefix)}</p>
        <dl
          className={cn(
            "grid grid-cols-2 gap-x-6 gap-y-2 text-[13px]",
            facts.length > 3 ? "sm:grid-cols-4" : "sm:grid-cols-3",
          )}
        >
          {facts.map((fact) => (
            <Fact key={fact.label} label={fact.label}>
              {fact.value}
            </Fact>
          ))}
        </dl>
      </div>
      {status === "active" && (
        <Button
          variant="secondary"
          size="sm"
          className="self-start"
          onClick={onRevoke}
          aria-label={`Revoke the key ${key.name}`}
        >
          Revoke
        </Button>
      )}
    </li>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-semibold tracking-wide text-ink-muted uppercase">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}
