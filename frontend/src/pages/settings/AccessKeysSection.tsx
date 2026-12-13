import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, call } from "@/api/client";
import { ACCESS_KEYS_KEY, useAccessKeys, useApiMutation } from "@/api/hooks";
import type { AccessKey, AccessKeyScope, AccessKeyStatus } from "@/api/types";
import { Badge, Button, ConfirmDialog, ErrorNote, Spinner, cn, type Tone } from "@/components/ui";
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
import { useFocusRescue } from "./focus";

export const STATUS_TONE: Record<AccessKeyStatus, Tone> = {
  active: "teal",
  expired: "yellow",
  revoked: "neutral",
};
export const SCOPE_TONE: Record<AccessKeyScope, Tone> = { read: "neutral", read_write: "blue" };

/** The current time, refreshed every minute, so a key that runs out while the page is open shows as expired. */
export function useNow(intervalMs = 60_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
}

/**
 * The person's access keys: the list, and making and revoking them. This is the way to connect an assistant that
 * cannot sign in (Claude Code, an editor, a script); a connector that can sign in does not need one. A key acts
 * as its owner (their role, their committees), so the words here say so. Anyone signed in may have keys; there
 * is no permission to hold.
 */
export function AccessKeysSection() {
  const headingId = useId();
  const keys = useAccessKeys();
  const now = useNow();
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<AccessKey | null>(null);

  // A revoked key has no Revoke button any more, and once ten keys are active "Create key" is switched off (a
  // disabled button cannot hold focus), so after either dialog closes the heading catches focus if it fell.
  const heading = useRef<HTMLHeadingElement>(null);
  const rescueFocus = useFocusRescue(heading, creating || revoking !== null);

  const revoke = useApiMutation(
    (key: AccessKey) => call(api.DELETE("/api/v1/me/tokens/{id}/", { params: { path: { id: key.id } } })),
    {
      invalidate: [ACCESS_KEYS_KEY],
      toastError: false,
      success: "Key revoked.",
      onSuccess: () => {
        setRevoking(null);
        rescueFocus();
      },
    },
  );

  const atLimit = keys.data ? atKeyLimit(keys.data, now) : false;

  return (
    <section aria-labelledby={headingId} className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 id={headingId} ref={heading} tabIndex={-1} className="font-medium">
            Access keys
          </h3>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            A key is a long password you paste into an assistant’s settings. Like a connection, it acts as you
            and you can revoke it at any time.
          </p>
        </div>
        <Button onClick={() => setCreating(true)} disabled={keys.isPending || atLimit}>
          Create key
        </Button>
      </div>
      {atLimit && (
        <p className="text-[13px] text-ink-muted">
          You have {MAX_ACTIVE_KEYS} active keys, which is the most allowed. Revoke one to make another.
        </p>
      )}

      {keys.isPending && <Spinner label="Loading your keys" />}
      {keys.isError && <ErrorNote error={keys.error} />}
      {keys.data && keys.data.length === 0 && <p className="text-ink-muted">No access keys yet.</p>}
      {keys.data && keys.data.length > 0 && (
        <>
          <ul
            aria-label="Your access keys"
            className="divide-y divide-line overflow-hidden rounded-lg border border-line"
          >
            {keys.data.map((key) => (
              <KeyRow key={key.id} accessKey={key} now={now} onRevoke={() => setRevoking(key)} />
            ))}
          </ul>
          <p className="text-[13px] text-ink-muted">{LAST_USED_NOTE}</p>
        </>
      )}

      {creating && (
        <CreateKeyDialog
          onClose={() => {
            setCreating(false);
            rescueFocus();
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
    </section>
  );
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
    <li className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-start sm:justify-between">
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

export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-semibold tracking-wide text-ink-muted uppercase">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}
