import { ChevronDown, ExternalLink } from "lucide-react";
import { useId, useRef, useState } from "react";
import { api, call } from "@/api/client";
import { CONNECTIONS_KEY, useAccessKeys, useApiMutation, useConnections } from "@/api/hooks";
import type { AssistantConnection } from "@/api/types";
import { CopyButton } from "@/components/CopyButton";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  ErrorNote,
  Input,
  LinkButton,
  Spinner,
  buttonClass,
} from "@/components/ui";
import { activeKeyCount, scopeLabel } from "@/lib/accessKeys";
import {
  CLAUDE_CONNECTORS_URL,
  CONNECTION_NOTE,
  TUTORIAL_PATH,
  connectionFacts,
  connectionStatus,
  connectorAddress,
  isLocalOrigin,
} from "@/lib/assistantAccess";
import { AccessKeysSection, Facts, SCOPE_TONE, useNow } from "./AccessKeysSection";
import { useFocusRescue } from "./focus";

/**
 * The Profile page's "AI assistants" tab: the assistants that are connected, the easy way to connect Claude (an
 * address to paste and a step-by-step tutorial), and the access keys for assistants that cannot sign in (folded
 * away). Anyone signed in may use it; there is no permission to hold.
 */
export function AssistantAccessCard() {
  return (
    <Card padded={false}>
      <div className="divide-y divide-line">
        <Connections />
        <ConnectClaude />
        <MoreWays />
        <p className="px-5 py-4 text-sm text-ink-muted">
          An assistant acts as you: your role and your committees, and nothing more. Changes it makes are
          recorded under your name, marked “via MCP”. What it looks up is sent to the AI service you use it
          with.
        </p>
      </div>
    </Card>
  );
}

/** The easy way: what to do in Claude, the address to paste, and the tutorial. */
function ConnectClaude() {
  const headingId = useId();
  const origin = window.location.origin;
  const address = connectorAddress(origin);
  return (
    <section aria-labelledby={headingId} className="space-y-3 p-5">
      <h2 id={headingId} className="section-title">
        Connect Claude
      </h2>
      <p>
        In Claude, open <strong className="font-medium">Settings</strong>,{" "}
        <strong className="font-medium">Plugins</strong>, <strong className="font-medium">Add</strong>, then{" "}
        <strong className="font-medium">Add custom connector</strong>, and paste this address. Then choose{" "}
        <strong className="font-medium">Connect</strong> and sign in here: you decide what Claude may do.
      </p>
      <div>
        <label htmlFor="connector-address" className="mb-1 block text-sm font-medium">
          Connector address
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            id="connector-address"
            readOnly
            value={address}
            spellCheck={false}
            className="min-w-[min(16rem,100%)] flex-1 font-mono text-sm"
            onFocus={(event) => event.currentTarget.select()}
          />
          <CopyButton text={address} label="Copy address" what="Address" />
        </div>
        {isLocalOrigin(origin) && (
          <p className="mt-2 text-sm text-ink-muted">
            You are on a development site. Claude adds connectors from its own servers, so it cannot reach
            this address: it only works on the live site.
          </p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <LinkButton to={TUTORIAL_PATH}>View tutorial</LinkButton>
        <a
          href={CLAUDE_CONNECTORS_URL}
          target="_blank"
          rel="noopener noreferrer"
          className={buttonClass("secondary", "md")}
        >
          Open Claude connectors
          <ExternalLink className="size-4" aria-hidden />
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      </div>
    </section>
  );
}

/** The assistants that signed in, and ending them. */
function Connections() {
  const headingId = useId();
  const connections = useConnections();
  const now = useNow();
  const [ending, setEnding] = useState<AssistantConnection | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  // The row's Disconnect button is gone once it has worked, so the heading catches focus if it fell.
  const rescueFocus = useFocusRescue(heading, ending !== null);

  const disconnect = useApiMutation(
    (connection: AssistantConnection) =>
      call(api.DELETE("/api/v1/me/connections/{id}/", { params: { path: { id: connection.id } } })),
    {
      invalidate: [CONNECTIONS_KEY],
      toastError: false,
      success: "Assistant disconnected.",
      onSuccess: () => {
        setEnding(null);
        rescueFocus();
      },
    },
  );

  const working = (connections.data ?? []).filter((c) => connectionStatus(c, now) === "active");
  return (
    <section aria-labelledby={headingId} className="space-y-3 p-5">
      <h2 id={headingId} ref={heading} tabIndex={-1} className="section-title">
        Connected assistants
      </h2>
      {connections.isPending && <Spinner label="Loading your connections" />}
      {connections.isError && <ErrorNote error={connections.error} />}
      {connections.data && working.length === 0 && (
        <p className="text-ink-muted">Nothing is connected yet.</p>
      )}
      {working.length > 0 && (
        <>
          <ul
            aria-labelledby={headingId}
            className="divide-y divide-line overflow-hidden rounded-lg border border-line"
          >
            {working.map((connection) => (
              <ConnectionRow
                key={connection.id}
                connection={connection}
                onEnd={() => setEnding(connection)}
              />
            ))}
          </ul>
          <p className="text-sm text-ink-muted">{CONNECTION_NOTE}</p>
        </>
      )}
      {ending && (
        <ConfirmDialog
          title="Disconnect this assistant"
          description={`“${ending.name}” stops working straight away. You can connect it again whenever you like.`}
          confirmLabel="Disconnect"
          loading={disconnect.isPending}
          error={disconnect.error}
          onConfirm={() => disconnect.mutate(ending)}
          onClose={() => {
            disconnect.reset();
            setEnding(null);
          }}
        />
      )}
    </section>
  );
}

function ConnectionRow({ connection, onEnd }: { connection: AssistantConnection; onEnd: () => void }) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium break-words">{connection.name}</span>
          <Badge tone={SCOPE_TONE[connection.scope]}>{scopeLabel(connection.scope)}</Badge>
        </div>
        <Facts facts={connectionFacts(connection)} />
      </div>
      <Button variant="secondary" size="sm" onClick={onEnd} aria-label={`Disconnect ${connection.name}`}>
        Disconnect
      </Button>
    </li>
  );
}

/** Access keys, for assistants that cannot sign in: folded away so the easy way is the one people see. */
function MoreWays() {
  const keys = useAccessKeys();
  const active = keys.data ? activeKeyCount(keys.data) : 0;
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 p-5 marker:hidden hover:bg-surface-hover">
        <span className="min-w-0">
          <span className="block font-medium">Use an access key instead</span>
          <span className="block text-sm text-ink-muted">
            For Claude Code, editors and scripts, which cannot sign in
          </span>
        </span>
        <span className="flex shrink-0 items-center gap-2 text-sm text-ink-muted">
          {active > 0 && `${active} active`}
          <ChevronDown className="size-4 transition-transform group-open:rotate-180" aria-hidden />
        </span>
      </summary>
      <div className="px-5 pt-1 pb-5">
        <AccessKeysSection />
      </div>
    </details>
  );
}
