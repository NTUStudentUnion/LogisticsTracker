import { ArrowLeft, ArrowRight, Check, ChevronRight, ExternalLink } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CopyButton } from "@/components/CopyButton";
import { Button, Card, Input, LinkButton, buttonClass, cn } from "@/components/ui";
import { CLAUDE_CONNECTORS_URL, connectorAddress, isLocalOrigin } from "@/lib/assistantAccess";
import {
  CONNECTOR_NAME,
  STEP_PARAM,
  TUTORIAL_STEPS,
  TUTORIAL_TROUBLESHOOTING,
  screenshotUrl,
  stepIndex,
  stepValue,
  type TutorialVisual,
} from "@/lib/tutorial";

/**
 * How to connect Claude to the tracker, one step at a time. The steps are data in `lib/tutorial.ts`; this is
 * their layout. The step is in the address (`?step=3`), so Back and Forward move between steps, a reload keeps
 * the place and a step can be shared. Each step is its instruction, a few sentences, and something to look at:
 * the path to click, the two things to copy, or a screenshot of this site. The Back and Next bar sticks to the
 * bottom of the window while the step is taller than it (a screenshot of a whole screen is), so Next is never
 * out of reach.
 */
export function AssistantTutorialPage() {
  const [params, setParams] = useSearchParams();
  const current = stepIndex(params.get(STEP_PARAM));
  const step = TUTORIAL_STEPS[current] ?? TUTORIAL_STEPS[0]!;
  const last = current === TUTORIAL_STEPS.length - 1;
  const next = TUTORIAL_STEPS[current + 1];

  // After a person moves between steps, focus goes to the new heading so a screen reader starts reading
  // there. Not on arrival, and not when the browser's own Back button moves the step.
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);
  useEffect(() => {
    if (!moved.current) return;
    moved.current = false;
    heading.current?.focus();
  }, [current]);

  const go = (index: number) => {
    moved.current = true;
    setParams(
      (previous) => {
        const nextParams = new URLSearchParams(previous);
        const value = stepValue(index);
        if (value) nextParams.set(STEP_PARAM, value);
        else nextParams.delete(STEP_PARAM);
        return nextParams;
      },
      // A new history entry per step, so the browser's Back button goes back a step.
      { replace: false },
    );
  };

  return (
    <div className="mx-auto max-w-4xl">
      <Link
        to="/settings/profile"
        className="mb-4 inline-flex items-center gap-1 text-[13px] font-medium text-brand hover:underline"
      >
        <ArrowLeft className="size-4" aria-hidden />
        Back to your profile
      </Link>
      <header className="mb-6">
        <h1 className="page-title">Connect Claude</h1>
        <p className="mt-1 text-ink-muted">
          {TUTORIAL_STEPS.length} short steps. You choose what Claude may do, and you can disconnect it
          whenever you like.
        </p>
      </header>

      {isLocalOrigin(window.location.origin) && (
        <p className="mb-4 rounded-lg border border-line bg-surface-sunken px-4 py-3 text-[13px] text-ink-muted">
          You are on a development copy of the tracker. Claude adds connectors from its own servers, so it
          cannot reach this address: the steps work on the live site.
        </p>
      )}

      <Progress current={current} onGo={go} />

      <Card className="mt-5" padded={false}>
        {/* Keyed by the step, so the whole step is new each time and animates in (see .step-in). */}
        <div
          key={current}
          className="step-in grid gap-6 p-5 sm:p-7 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:gap-8"
        >
          <div className="min-w-0 space-y-4">
            <h2 ref={heading} tabIndex={-1} className="section-title text-[1.5rem]">
              {step.title}
            </h2>
            {step.body.map((paragraph) => (
              <p key={paragraph} className="max-w-prose">
                {paragraph}
              </p>
            ))}
            {current === 0 && (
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
            )}
          </div>
          <div className="min-w-0 space-y-4">
            {step.visuals.map((visual, index) => (
              <Visual key={index} visual={visual} />
            ))}
          </div>
        </div>

        <nav
          aria-label="Tutorial steps"
          className="sticky bottom-0 z-10 flex items-center justify-between gap-3 rounded-b-card border-t border-line bg-surface-sunken px-5 py-3 sm:px-7"
        >
          <Button variant="secondary" disabled={current === 0} onClick={() => go(current - 1)}>
            <ArrowLeft className="size-4" aria-hidden />
            Back
          </Button>
          <span className="text-[13px] text-ink-muted">
            Step {current + 1} of {TUTORIAL_STEPS.length}
          </span>
          {last || !next ? (
            <LinkButton to="/settings/profile">Back to your profile</LinkButton>
          ) : (
            <Button onClick={() => go(current + 1)}>
              Next<span className="sr-only">: {next.short}</span>
              <ArrowRight className="size-4" aria-hidden />
            </Button>
          )}
        </nav>
      </Card>

      <Troubleshooting />
    </div>
  );
}

/**
 * Where you are: a row of the steps, each one a button, so any step can be reached. Done steps are ticked,
 * the current one is filled. The names show from the `sm` breakpoint; on a phone the numbers alone fit.
 */
function Progress({ current, onGo }: { current: number; onGo: (index: number) => void }) {
  return (
    <ol className="flex items-center" aria-label="Steps">
      {TUTORIAL_STEPS.map((step, index) => {
        const done = index < current;
        const here = index === current;
        return (
          <li
            key={step.title}
            className={cn("flex items-center", index < TUTORIAL_STEPS.length - 1 && "flex-1")}
          >
            <button
              type="button"
              onClick={() => onGo(index)}
              aria-current={here ? "step" : undefined}
              className="group flex items-center gap-2 rounded-full py-1 pr-1 text-left sm:pr-3"
            >
              <span
                aria-hidden
                className={cn(
                  "grid size-8 shrink-0 place-items-center rounded-full border-2 text-sm font-semibold",
                  here && "border-brand-solid bg-brand-solid text-on-brand",
                  done && "border-brand bg-surface text-brand",
                  !here &&
                    !done &&
                    "border-line-strong bg-surface text-ink-muted group-hover:bg-surface-hover",
                )}
              >
                {done ? <Check className="size-4" /> : index + 1}
              </span>
              <span
                aria-hidden
                className={cn(
                  "hidden text-[13px] sm:inline",
                  here ? "font-semibold text-ink" : "text-ink-muted group-hover:text-ink",
                )}
              >
                {step.short}
              </span>
              <span className="sr-only">
                Step {index + 1}: {step.short}
                {done ? ", done" : ""}
              </span>
            </button>
            {index < TUTORIAL_STEPS.length - 1 && (
              <span
                aria-hidden
                className={cn(
                  "mx-1 h-0.5 min-w-3 flex-1 rounded-full sm:mx-2",
                  done ? "bg-brand" : "bg-line",
                )}
              />
            )}
          </li>
        );
      })}
    </ol>
  );
}

function Visual({ visual }: { visual: TutorialVisual }) {
  switch (visual.kind) {
    case "trail":
      return <Trail items={visual.items} />;
    case "fields":
      return <CopyFields />;
    case "screenshot":
      return <Screenshot {...visual} />;
  }
}

/** A path through someone else's app, as the things to click in order, the last one being the goal. */
function Trail({ items }: { items: readonly string[] }) {
  return (
    <ol
      aria-label="Where to click"
      className="flex flex-wrap items-center gap-x-1 gap-y-2 rounded-lg border border-line bg-surface-sunken p-4"
    >
      {items.map((item, index) => {
        const goal = index === items.length - 1;
        return (
          <li key={item} className="flex items-center gap-1">
            <span
              className={cn(
                "rounded-md border px-3 py-1.5 font-medium",
                goal ? "border-brand-solid bg-brand-solid text-on-brand" : "border-line-strong bg-surface",
              )}
            >
              {item}
            </span>
            {!goal && <ChevronRight className="size-4 text-ink-muted" aria-hidden />}
          </li>
        );
      })}
    </ol>
  );
}

/** The two things Claude's form asks for, each with its own copy button. */
function CopyFields() {
  const nameId = useId();
  const addressId = useId();
  const address = connectorAddress(window.location.origin);
  return (
    <div className="space-y-4 rounded-lg border border-line bg-surface-sunken p-4">
      <div>
        <label htmlFor={nameId} className="mb-1 block text-[13px] font-medium">
          Name
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            id={nameId}
            readOnly
            value={CONNECTOR_NAME}
            className="min-w-48 flex-1"
            onFocus={(event) => event.currentTarget.select()}
          />
          <CopyButton text={CONNECTOR_NAME} label="Copy name" what="Name" />
        </div>
      </div>
      <div>
        <label htmlFor={addressId} className="mb-1 block text-[13px] font-medium">
          Address
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            id={addressId}
            readOnly
            value={address}
            spellCheck={false}
            className="min-w-48 flex-1 font-mono text-[13px]"
            onFocus={(event) => event.currentTarget.select()}
          />
          <CopyButton text={address} label="Copy address" what="Address" />
        </div>
      </div>
    </div>
  );
}

/** A screenshot, at its own size (never stretched), or nothing while the file has not been added. */
function Screenshot({ file, alt, caption }: { file: string; alt: string; caption: string }) {
  const src = screenshotUrl(file);
  if (!src) return null;
  return (
    <figure className="space-y-2">
      <div className="rounded-lg border border-line-strong bg-surface-sunken p-2">
        <img src={src} alt={alt} className="mx-auto h-auto max-h-[36rem] w-auto max-w-full rounded-md" />
      </div>
      <figcaption className="text-[13px] text-ink-muted">{caption}</figcaption>
    </figure>
  );
}

/** What to try when it does not work, folded away so it is there when needed and not in the way. */
function Troubleshooting() {
  return (
    <details className="group mt-5 rounded-card border border-line bg-surface shadow-card">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-5 py-4 font-medium marker:hidden">
        Something not working?
        <ChevronRight
          className="size-4 text-ink-muted transition-transform group-open:rotate-90"
          aria-hidden
        />
      </summary>
      <dl className="divide-y divide-line border-t border-line">
        {TUTORIAL_TROUBLESHOOTING.map((item) => (
          <div key={item.question} className="px-5 py-4">
            <dt className="font-medium">{item.question}</dt>
            <dd className="mt-1 max-w-prose text-ink-muted">{item.answer}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
