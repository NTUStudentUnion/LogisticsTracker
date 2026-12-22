import { Check, Minus, X } from "lucide-react";
import type { Step, StepState } from "@/lib/lifecycle";
import { cn } from "./ui";

/** Said before each step's name, so that nothing rests on the colour or the shape of its dot. */
const STATE_WORDS: Record<StepState, string> = {
  done: "Done",
  current: "Now",
  late: "Overdue",
  upcoming: "Not yet",
  rejected: "Stopped",
  cancelled: "Stopped",
};

const dotClass: Record<StepState, string> = {
  done: "bg-brand-solid text-on-brand",
  current: "border-2 border-brand bg-surface ring-4 ring-tone-blue",
  late: "border-2 border-danger bg-surface ring-4 ring-tone-coral",
  upcoming: "border-2 border-line-strong bg-surface",
  rejected: "bg-danger-solid text-on-danger",
  cancelled: "bg-tone-neutral text-tone-neutral-ink",
};

function Dot({ state }: { state: StepState }) {
  return (
    <span aria-hidden className={cn("grid size-6 shrink-0 place-items-center rounded-full", dotClass[state])}>
      {state === "done" && <Check className="size-3.5" strokeWidth={3} />}
      {state === "rejected" && <X className="size-3.5" strokeWidth={3} />}
      {state === "cancelled" && <Minus className="size-3.5" strokeWidth={3} />}
      {state === "current" && <span className="size-2 rounded-full bg-brand" />}
      {state === "late" && <span className="size-2 rounded-full bg-danger" />}
    </span>
  );
}

/**
 * A record's life as a rail: down the page on a phone, across it from `sm`. The line behind each step that
 * has been reached fills once as the page opens, which shows how far along the record is.
 */
export function Lifecycle({ steps, label }: { steps: Step[]; label: string }) {
  return (
    <ol aria-label={label} className="sm:grid sm:auto-cols-fr sm:grid-flow-col">
      {steps.map((step, index) => {
        const next = steps[index + 1];
        const reached = next && next.state !== "upcoming";
        const now = step.state === "current" || step.state === "late";
        return (
          <li
            key={step.label}
            aria-current={now ? "step" : undefined}
            className="relative flex gap-3 pb-5 last:pb-0 sm:block sm:pr-4 sm:pb-0"
          >
            {next && (
              <span
                aria-hidden
                className={cn(
                  "absolute top-7 bottom-1 left-[calc(0.75rem-1px)] w-0.5 rounded-full",
                  "sm:top-[calc(0.75rem-1px)] sm:right-2 sm:bottom-auto sm:left-8 sm:h-0.5 sm:w-auto",
                  reached
                    ? "origin-top animate-rail-down bg-brand-solid sm:origin-left sm:animate-rail-across"
                    : "bg-line",
                )}
                style={{ animationDelay: `${index * 140}ms` }}
              />
            )}
            <Dot state={step.state} />
            <div className="min-w-0 sm:mt-2">
              <p
                className={cn(
                  "leading-6 font-semibold",
                  step.state === "upcoming" && "font-medium text-ink-muted",
                  (step.state === "late" || step.state === "rejected") && "text-danger",
                )}
              >
                <span className="sr-only">{STATE_WORDS[step.state]}: </span>
                {step.label}
              </p>
              {step.lines.map((line) => (
                <p key={line} className="text-sm text-ink-muted">
                  {line}
                </p>
              ))}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
