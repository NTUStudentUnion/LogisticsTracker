import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, call } from "@/api/client";
import { ACCESS_KEYS_KEY, useApiMutation } from "@/api/hooks";
import type { AccessKey, AccessKeyCreate, AccessKeyScope, KeyExpiryDays } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { CopyButton } from "@/components/CopyButton";
import { Button, ConfirmDialog, ErrorNote, Field, Input, Modal, Notice, Select, cn } from "@/components/ui";
import {
  DEFAULT_EXPIRY_DAYS,
  DEFAULT_SCOPE,
  EXPIRY_CHOICES,
  KEY_NAME_MAX_LENGTH,
  SCOPE_CHOICES,
  claudeCodeCommand,
  curlCommand,
  expiryDate,
  jsonConfig,
  keyNameProblem,
  mcpUrl,
  powerShellCommand,
  warnBeforeClosing,
} from "@/lib/accessKeys";
import { formatDate } from "@/lib/format";

/** Roles that hold none of these can look but not change anything, so a "read and act" key adds nothing for them. */
const CHANGING_PERMISSIONS = ["loans.request", "loans.manage", "storage.request", "storage.manage"];

const FORM_ID = "create-key-form";

/** What the page keeps once a key exists: the key itself and the non-secret details of it. */
interface Created {
  secret: string;
  key: AccessKey;
}

/**
 * Makes an access key, then shows it once.
 *
 * The key lives in this component's state and nowhere else: not in the React Query cache (the mutation
 * returns everything except the secret), not in localStorage, not in a URL. The dialog is mounted only
 * while it is open, so closing it unmounts this component and the key is gone from the page.
 *
 * Because that is the only copy, closing the panel before the key has been copied (Escape, the Close button
 * or Done) asks first, so a stray key press cannot lose a key that now exists, counts towards the limit and
 * that nobody has.
 */
export function CreateKeyDialog({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [scope, setScope] = useState<AccessKeyScope>(DEFAULT_SCOPE);
  const [days, setDays] = useState<KeyExpiryDays>(DEFAULT_EXPIRY_DAYS);
  const [nameProblem, setNameProblem] = useState<string | null>(null);
  const [created, setCreated] = useState<Created | null>(null);
  // Whether the key has been copied (a copy button, or by hand), and whether the "not copied" question is up.
  const [copied, setCopied] = useState(false);
  const [confirmingClose, setConfirmingClose] = useState(false);
  // The moment the dialog opened: what the "stops working on" date is counted from.
  const [openedAt] = useState(() => new Date());
  const queryClient = useQueryClient();

  const create = useApiMutation(
    async (body: AccessKeyCreate) => {
      const { token, ...key } = await call(api.POST("/api/v1/me/tokens/", { body }));
      setCreated({ secret: token, key });
      // React Query keeps what a mutation returns, so hand it everything except the secret.
      return key;
    },
    {
      invalidate: [ACCESS_KEYS_KEY],
      toastError: false,
      // A refusal such as "you already have 10 active keys" means the list behind the dialog is out of date.
      onError: () => void queryClient.invalidateQueries({ queryKey: ACCESS_KEYS_KEY }),
    },
  );

  const fieldError = (field: string) =>
    create.error instanceof ApiError ? create.error.fields[field] : undefined;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const problem = keyNameProblem(name);
    setNameProblem(problem);
    if (problem) return;
    create.mutate({ name: name.trim(), scope, expires_in_days: days });
  };

  // Closing while the request is still on its way would lose a key that then exists but was never shown.
  const requestClose = (open: boolean) => {
    if (!open && !create.isPending) onClose();
  };

  if (created) {
    // Escape, the Close button and Done all come through here: ask first if the key is not copied yet.
    const tryClose = () => {
      if (warnBeforeClosing({ keyShown: true, copied })) setConfirmingClose(true);
      else onClose();
    };
    return (
      <>
        <Modal
          open
          wide
          closeOnOutsideClick={false}
          onOpenChange={(open) => !open && tryClose()}
          title="Your new key"
          description={`“${created.key.name}” is ready to use.`}
          footer={<Button onClick={tryClose}>Done</Button>}
        >
          <KeyReveal secret={created.secret} onCopied={() => setCopied(true)} />
        </Modal>
        {confirmingClose && (
          <ConfirmDialog
            title="Close without copying the key?"
            description="You have not copied the key, and it cannot be shown again. If you close this now, you will have to revoke the key and make another."
            confirmLabel="Close anyway"
            cancelLabel="Go back and copy it"
            onConfirm={onClose}
            onClose={() => setConfirmingClose(false)}
          />
        )}
      </>
    );
  }

  return (
    <Modal
      open
      onOpenChange={requestClose}
      title="Create an access key"
      description="A key lets one assistant act as you. You see it once, straight after making it."
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={create.isPending}>
            Cancel
          </Button>
          <Button type="submit" form={FORM_ID} loading={create.isPending}>
            Create key
          </Button>
        </>
      }
    >
      <form id={FORM_ID} className="space-y-4" onSubmit={submit} noValidate>
        <Field
          label="Name"
          required
          hint="Where it will be used, so you can recognise it later. For example: Laptop assistant."
          error={nameProblem ?? fieldError("name")}
        >
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={KEY_NAME_MAX_LENGTH}
            autoComplete="off"
            required
          />
        </Field>

        <ScopeChoice value={scope} onChange={setScope} />

        <Field
          label="Stops working after"
          hint={`The key stops working on ${formatDate(expiryDate(days, openedAt))}. Make a new one then.`}
          error={fieldError("expires_in_days")}
        >
          <Select value={days} onChange={(event) => setDays(Number(event.target.value) as KeyExpiryDays)}>
            {EXPIRY_CHOICES.map((choice) => (
              <option key={choice.days} value={choice.days}>
                {choice.label}
                {choice.days === DEFAULT_EXPIRY_DAYS ? " (recommended)" : ""}
              </option>
            ))}
          </Select>
        </Field>

        <ErrorNote error={shownBesideFields(create.error) ? null : create.error} />
      </form>
    </Modal>
  );
}

/** True for a validation error that the name and lifetime fields already show, so the note need not repeat it. */
function shownBesideFields(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  const keys = Object.keys(error.fields);
  return keys.length > 0 && keys.every((key) => key === "name" || key === "expires_in_days");
}

/** Read only (the default) or read and act, as a radio group with a plain description of each. */
function ScopeChoice({
  value,
  onChange,
}: {
  value: AccessKeyScope;
  onChange: (scope: AccessKeyScope) => void;
}) {
  const { canAny } = useAuth();
  const canChange = canAny(...CHANGING_PERMISSIONS);
  return (
    <fieldset>
      <legend className="mb-1 text-[13px] font-medium text-ink">What the assistant may do</legend>
      <div className="grid gap-2">
        {SCOPE_CHOICES.map((choice) => (
          <label
            key={choice.value}
            className={cn(
              "flex cursor-pointer items-start gap-3 rounded-lg border border-line-strong bg-surface p-3",
              "hover:bg-surface-hover has-[:checked]:border-brand has-[:checked]:bg-surface-hover",
            )}
          >
            <input
              type="radio"
              name="key-scope"
              value={choice.value}
              checked={value === choice.value}
              onChange={() => onChange(choice.value)}
              className="mt-1 size-4 shrink-0 accent-brand"
            />
            <span className="min-w-0">
              <span className="font-medium">{choice.label}</span>
              {choice.value === DEFAULT_SCOPE && (
                <span className="ml-2 text-xs font-normal text-ink-muted">Recommended</span>
              )}
              <span className="mt-0.5 block text-[13px] text-ink-muted">{choice.description}</span>
            </span>
          </label>
        ))}
      </div>
      {/* Always on the page, so a screen reader announces the warning when it appears as the choice changes. */}
      <div role="status">
        {value === "read_write" && (
          <Notice tone="warning" title="Think before you choose this" className="mt-3">
            <p>
              The assistant will be able to make changes as you, and they are real: requests are sent, and
              people are emailed under the Operations Support Committee’s name.
              {!canChange &&
                " Your role cannot change anything in the tracker, so this key could not either."}
            </p>
            <p className="mt-2">
              Names, notes and other text in the tracker were typed by other people, and can try to steer an
              assistant into doing something you did not ask for. Ask the assistant to tell you what it is
              about to do, and read each change before it goes ahead. What it reads and writes is shared with
              the AI service it runs on.
            </p>
          </Notice>
        )}
      </div>
    </fieldset>
  );
}

/**
 * The key, once, with the address and ready-to-paste setup lines. Focus goes to the warning (not the key,
 * so a screen reader does not read the secret aloud before the person has heard it will not be shown again).
 */
function KeyReveal({ secret, onCopied }: { secret: string; onCopied: () => void }) {
  const url = mcpUrl(window.location.origin);
  const warning = useRef<HTMLDivElement>(null);
  const keyField = useRef<HTMLInputElement>(null);
  useEffect(() => {
    warning.current?.focus();
  }, []);

  return (
    <>
      <div ref={warning} tabIndex={-1}>
        <Notice tone="warning" title="Copy this key now">
          <p>
            This is the only time it is shown. It cannot be looked up later. If you lose it, revoke it and
            make a new one. Treat it like a password: do not share it or paste it into a document or chat.
          </p>
        </Notice>
      </div>

      <div>
        <Field label="Your access key">
          <Input
            ref={keyField}
            readOnly
            value={secret}
            spellCheck={false}
            autoComplete="off"
            className="font-mono text-[13px]"
            onFocus={(event) => event.currentTarget.select()}
            onCopy={onCopied}
          />
        </Field>
        <div className="mt-2">
          <CopyButton
            text={secret}
            label="Copy key"
            what="Key"
            variant="primary"
            size="md"
            onCopied={onCopied}
            onFailed={() => keyField.current?.select()}
          />
        </div>
      </div>

      <div>
        <Field label="Address to connect to">
          <Input
            readOnly
            value={url}
            spellCheck={false}
            className="font-mono text-[13px]"
            onFocus={(e) => e.currentTarget.select()}
          />
        </Field>
        <div className="mt-2">
          <CopyButton text={url} label="Copy address" what="Address" />
        </div>
      </div>

      <div className="space-y-4 border-t border-line pt-4">
        <div>
          <h3 className="font-medium">Set up your assistant</h3>
          <p className="mt-0.5 text-[13px] text-ink-muted">
            Each of these already has your key in it, so keep them out of shared documents, chat and version
            control.
          </p>
        </div>
        <Snippet
          title="Claude Code"
          copyName="Command"
          accessibleName="Copy the Claude Code command"
          hint={
            <>
              Run this in a terminal, in the folder you want to use it from. Add{" "}
              <code className="font-mono">--scope user</code> to use it in every folder.
            </>
          }
          text={claudeCodeCommand(url, secret)}
          onCopied={onCopied}
        />
        <Snippet
          title="Other editors (JSON)"
          copyName="Settings"
          accessibleName="Copy the editor settings"
          hint={
            <>
              For editors that take an address and headers, such as Cursor, or a project’s{" "}
              <code className="font-mono">.mcp.json</code> for Claude Code. VS Code uses the same with{" "}
              <code className="font-mono">servers</code> in place of{" "}
              <code className="font-mono">mcpServers</code>.
            </>
          }
          text={jsonConfig(url, secret)}
          onCopied={onCopied}
        />
        <Snippet
          title="Check it with curl (macOS, Linux, Git Bash)"
          copyName="Command"
          accessibleName="Copy the curl command"
          hint="Asks the tracker who the key belongs to. You should see your own name and role. On Windows, use the PowerShell line below instead: curl there is a different command."
          text={curlCommand(url, secret)}
          onCopied={onCopied}
        />
        <Snippet
          title="Check it in Windows PowerShell"
          copyName="Command"
          accessibleName="Copy the PowerShell command"
          hint="The same check for Windows PowerShell. You should see your own name and role in the answer."
          text={powerShellCommand(url, secret)}
          onCopied={onCopied}
        />
      </div>
    </>
  );
}

function Snippet({
  title,
  copyName,
  accessibleName,
  hint,
  text,
  onCopied,
}: {
  title: string;
  /** The noun in "Command copied.". */
  copyName: string;
  accessibleName: string;
  hint: ReactNode;
  text: string;
  /** Every snippet holds the key, so copying one counts as having copied the key. */
  onCopied: () => void;
}) {
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-medium">{title}</h4>
        <CopyButton
          text={text}
          label="Copy"
          what={copyName}
          accessibleName={accessibleName}
          onCopied={onCopied}
        />
      </div>
      <p className="mt-0.5 mb-2 text-[13px] text-ink-muted">{hint}</p>
      <pre
        onCopy={onCopied}
        className="rounded-lg border border-line bg-surface-sunken p-3 font-mono text-[12.5px] leading-relaxed break-all whitespace-pre-wrap text-ink select-all"
      >
        {text}
      </pre>
    </div>
  );
}
