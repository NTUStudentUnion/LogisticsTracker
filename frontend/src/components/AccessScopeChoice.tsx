import type { AccessKeyScope } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { Notice, cn } from "@/components/ui";
import { DEFAULT_SCOPE, SCOPE_CHOICES } from "@/lib/accessKeys";
import { CHANGING_PERMISSIONS } from "@/lib/assistantAccess";

/**
 * What an assistant may do, as a radio group with a plain description of each choice: read only (the default,
 * and always the one that is selected first) or read and act. Used where a person makes an access key and on the
 * consent screen where an assistant is signed in, so both say the same things in the same words.
 *
 * `subject` is what is being made, for the one sentence that names it ("this key could not either").
 */
export function AccessScopeChoice({
  value,
  onChange,
  name,
  subject,
}: {
  value: AccessKeyScope;
  onChange: (scope: AccessKeyScope) => void;
  /** The radio group's name: unique on the page. */
  name: string;
  subject: "key" | "connection";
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
              name={name}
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
                ` Your role cannot change anything in the tracker, so this ${subject} could not either.`}
            </p>
            <p className="mt-2">
              Names, notes and other text in the tracker were typed by other people, and can try to steer an
              assistant into doing something you did not ask for. Ask it to tell you what it is about to do,
              and read each change before it goes ahead.
            </p>
          </Notice>
        )}
      </div>
    </fieldset>
  );
}
