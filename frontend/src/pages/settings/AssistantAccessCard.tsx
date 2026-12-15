import { ExternalLink } from "lucide-react";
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
  cn,
} from "@/components/ui";
import { activeKeyCount, scopeLabel, statusLabel } from "@/lib/accessKeys";
import {
  CLAUDE_CONNECTORS_URL,
  CONNECTION_NOTE,
  TUTORIAL_PATH,
  connectionFacts,
  connectionStatus,
  connectorAddress,
  isLocalOrigin,
} from "@/lib/assistantAccess";
import { AccessKeysSection, Fact, SCOPE_TONE, STATUS_TONE, useNow } from "./AccessKeysSection";
import { useFocusRescue } from "./focus";

/**
 * The Profile page's "AI assistant access": a few plain words, the easy way to connect Claude (an address to
 * paste and a step-by-step tutorial), the access keys for assistants that cannot sign in (folded away), and
 * the assistants that are connected. Anyone signed in may use it; there is no permission to hold.
 */
export function AssistantAccessCard() {
  const headingId = useId();
  return (
    <Card padded={false}>
      <section aria-labelledby={headingId} className="divide-y divide-line">
        <div className="space-y-2 p-5">
          <h2 id={headingId} className="section-title">
            AI assistant access
          </h2>
          <p>
            Let an AI assistant, such as Claude, look things up in the tracker and make requests for you. It
            acts as you: your role and your committees, and nothing more.
          </p>
          <p className="text-[13px] text-ink-muted">
            Changes it makes are recorded under your name, marked “via MCP”. What it looks up is sent to the
            AI service you use it with.
          </p>
        </div>
        <ConnectClaude />
        <MoreWays />
        <Connections />
      </section>
    </Card>
  );
}

/** The easy way: three steps, the address to paste, and the tutorial. */
function ConnectClaude() {
  const headingId = useId();
  const origin = window.location.origin;
  const address = connectorAddress(origin);
  return (
    <div aria-labelledby={headingId} role="group" className="space-y-3 p-5">
      <h3 id={headingId} className="font-medium">
        Connect Claude
      </h3>
      <ol className="list-decimal space-y-1 pl-5">
        <li>
          In Claude, open <strong className="font-medium">Settings</strong>, then{" "}
          <strong className="font-medium">Plugins</strong>, and choose{" "}
          <strong className="font-medium">Add</strong>, then{" "}
          <strong className="font-medium">Add custom connector</strong>.
        </li>
        <li>Paste this address, choose Continue, and add it. Claude fills in the rest.</li>
        <li>
          Choose <strong className="font-medium">Connect</strong>, and sign in here. You decide what Claude
          may do.
        </li>
      </ol>
      <div>
        <label htmlFor="connector-address" className="mb-1 block text-[13px] font-medium">
          Connector address
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            id="connector-address"
            readOnly
            value={address}
            spellCheck={false}
            className="min-w-0 flex-1 font-mono text-[13px]"
            onFocus={(event) => event.currentTarget.select()}
          />
          <CopyButton text={address} label="Copy address" what="Address" />
        </div>
        {isLocalOrigin(origin) && (
          <p className="mt-2 text-[13px] text-ink-muted">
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
    </div>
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
    <div className="space-y-3 p-5">
      <h3 id={headingId} ref={heading} tabIndex={-1} className="font-medium">
        Connected assistants
      </h3>
      {connections.isPending && <Spinner label="Loading your connections" />}
      {connections.isError && <ErrorNote error={connections.error} />}
      {connections.data && working.length === 0 && (
        <p className="text-ink-muted">
          Nothing is connected yet. Claude will appear here once you connect it.
        </p>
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
                now={now}
                onEnd={() => setEnding(connection)}
              />
            ))}
          </ul>
          <p className="text-[13px] text-ink-muted">{CONNECTION_NOTE}</p>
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
    </div>
  );
}

function ConnectionRow({
  connection,
  now,
  onEnd,
}: {
  connection: AssistantConnection;
  now: Date;
  onEnd: () => void;
}) {
  const status = connectionStatus(connection, now);
  return (
    <li className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium break-words">{connection.name}</span>
          <Badge tone={SCOPE_TONE[connection.scope]}>{scopeLabel(connection.scope)}</Badge>
          <Badge tone={STATUS_TONE[status]}>{statusLabel(status)}</Badge>
        </div>
        <dl className={cn("grid grid-cols-2 gap-x-6 gap-y-2 text-[13px] sm:grid-cols-3")}>
          {connectionFacts(connection).map((fact) => (
            <Fact key={fact.label} label={fact.label}>
              {fact.value}
            </Fact>
          ))}
        </dl>
      </div>
      <Button
        variant="secondary"
        size="sm"
        className="self-start"
        onClick={onEnd}
        aria-label={`Disconnect ${connection.name}`}
      >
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
      <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-2 p-5 marker:hidden">
        <span>
          <span className="font-medium">Use an access key instead</span>
          <span className="ml-2 text-[13px] text-ink-muted">
            For Claude Code, editors and scripts, which cannot sign in
          </span>
        </span>
        <span className="text-[13px] text-ink-muted">
          {active > 0 ? `${active} active · ` : ""}
          <span className="group-open:hidden">Show</span>
          <span className="hidden group-open:inline">Hide</span>
        </span>
      </summary>
      <div className="px-5 pb-5">
        <AccessKeysSection />
      </div>
    </details>
  );
}
