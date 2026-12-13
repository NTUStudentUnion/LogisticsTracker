import { ArrowLeft } from "lucide-react";
import { Link } from "react-router-dom";
import { CopyButton } from "@/components/CopyButton";
import { Card, Input, PageHeader } from "@/components/ui";
import { CLAUDE_CONNECTORS_URL, connectorAddress, isLocalOrigin } from "@/lib/assistantAccess";
import { TUTORIAL_STEPS, TUTORIAL_TROUBLESHOOTING, screenshotUrl } from "@/lib/tutorial";

const ADDRESS_PLACEHOLDER = "{address}";

/**
 * How to connect Claude to the tracker, step by step, with screenshots. The steps are data in `lib/tutorial.ts`;
 * this is only their layout. A step is a heading, a few plain sentences and, when there is one, a screenshot.
 * The connector address is this site's own, so the page is right on any copy of the tracker.
 */
export function AssistantTutorialPage() {
  const address = connectorAddress(window.location.origin);
  return (
    <div className="mx-auto max-w-3xl">
      <Link
        to="/settings/profile"
        className="mb-4 inline-flex items-center gap-1 text-[13px] font-medium text-brand hover:underline"
      >
        <ArrowLeft className="size-4" aria-hidden />
        Back to your profile
      </Link>
      <PageHeader
        title="Connect Claude to the tracker"
        subtitle="Five steps, about two minutes. You choose what Claude may do, and you can disconnect it whenever you like."
      />

      {isLocalOrigin(window.location.origin) && (
        <p className="mb-4 rounded-lg border border-line bg-surface-sunken px-4 py-3 text-[13px] text-ink-muted">
          You are on a development copy of the tracker. Claude adds connectors from its own servers, so it
          cannot reach this address: the steps work on the live site.
        </p>
      )}

      <ol className="space-y-4">
        {TUTORIAL_STEPS.map((step, index) => {
          const image = step.screenshot ? screenshotUrl(step.screenshot.file) : null;
          return (
            <li key={step.title}>
              <Card>
                <div className="flex items-start gap-3">
                  <span
                    aria-hidden
                    className="grid size-8 shrink-0 place-items-center rounded-full bg-brand-solid text-sm font-semibold text-on-brand"
                  >
                    {index + 1}
                  </span>
                  <div className="min-w-0 flex-1 space-y-3">
                    <h2 className="section-title">
                      <span className="sr-only">Step {index + 1}: </span>
                      {step.title}
                    </h2>
                    {step.body.map((paragraph) =>
                      paragraph === ADDRESS_PLACEHOLDER ? (
                        <div key={paragraph} className="flex flex-wrap items-center gap-2">
                          <Input
                            readOnly
                            aria-label="Connector address"
                            value={address}
                            spellCheck={false}
                            className="min-w-0 flex-1 font-mono text-[13px]"
                            onFocus={(event) => event.currentTarget.select()}
                          />
                          <CopyButton text={address} label="Copy address" what="Address" />
                        </div>
                      ) : (
                        <p key={paragraph}>{paragraph}</p>
                      ),
                    )}
                    {step.screenshot && image && (
                      <figure className="space-y-2">
                        <img
                          src={image}
                          alt={step.screenshot.alt}
                          loading="lazy"
                          className="mx-auto h-auto max-w-full rounded-lg border border-line-strong"
                        />
                        <figcaption className="text-[13px] text-ink-muted">
                          {step.screenshot.caption}
                        </figcaption>
                      </figure>
                    )}
                  </div>
                </div>
              </Card>
            </li>
          );
        })}
      </ol>

      <p className="mt-4 text-[13px] text-ink-muted">
        Claude’s connector settings are at{" "}
        <a
          href={CLAUDE_CONNECTORS_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-brand hover:underline"
        >
          claude.ai/settings/connectors<span className="sr-only"> (opens in a new tab)</span>
        </a>
        .
      </p>

      <section aria-labelledby="troubleshooting" className="mt-8 space-y-3">
        <h2 id="troubleshooting" className="section-title">
          If something does not work
        </h2>
        <Card padded={false}>
          <dl className="divide-y divide-line">
            {TUTORIAL_TROUBLESHOOTING.map((item) => (
              <div key={item.question} className="px-5 py-4">
                <dt className="font-medium">{item.question}</dt>
                <dd className="mt-1 text-ink-muted">{item.answer}</dd>
              </div>
            ))}
          </dl>
        </Card>
      </section>
    </div>
  );
}
