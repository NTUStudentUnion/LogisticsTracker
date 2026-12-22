import * as Popover from "@radix-ui/react-popover";
import { ChevronDown, X } from "lucide-react";
import { useContext, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { PickerPanel } from "@/components/PickerPanel";
import { Button, FieldLabelContext, cn, controlClass, menuMotionClass } from "@/components/ui";
import type { PickerGroup, PickerOption } from "@/lib/picker";

interface PickerBaseProps {
  options: PickerOption[];
  /** The categories in the order they are shown; options choose theirs with `group`. */
  groups: readonly PickerGroup[];
  /** What one option is called, singular ("committee"). */
  noun: string;
  /** What a category is called ("division", "room"). */
  groupNoun: string;
  searchPlaceholder?: string;
  className?: string;
}

/**
 * A choice from a long list: a button that looks like a `Select` and opens a panel with a search box,
 * category chips and the list (see `PickerPanel`). It stores a string, as the `Select` it replaces did.
 *
 * - `allLabel` ("All committees") adds a first row that chooses the empty value, for a filter.
 * - `required` keeps the browser's own "fill out this field" check working, although the control is a
 *   button: a hidden input holds the value and hands focus to the button.
 * - Pass `label` when the control is not inside a `Field`, so it has a name.
 */
export function Combobox({
  value,
  onChange,
  placeholder = "Choose",
  allLabel,
  showImages,
  required,
  disabled,
  label,
  id,
  className,
  ...base
}: PickerBaseProps & {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  allLabel?: string;
  showImages?: boolean;
  required?: boolean;
  disabled?: boolean;
  label?: string;
  id?: string;
}) {
  const [open, setOpen] = useState(false);
  const [seed, setSeed] = useState("");
  const valueId = useId();
  const fieldLabelId = useContext(FieldLabelContext);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const selected = useMemo(() => base.options.find((o) => o.value === value), [base.options, value]);
  const selectedSet = useMemo(() => new Set(value === "" && !allLabel ? [] : [value]), [value, allLabel]);

  const text = selected ? selected.label : value === "" && allLabel ? allLabel : placeholder;
  const hasValue = Boolean(selected) || (value === "" && Boolean(allLabel));

  const openWith = (query: string) => {
    setSeed(query);
    setOpen(true);
  };

  // Typing a letter on the button opens the list with it already in the search box, as a native select
  // jumps to a letter; the arrow keys open it too.
  const onTriggerKey = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (disabled || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      openWith("");
    } else if (event.key.length === 1 && event.key !== " ") {
      event.preventDefault();
      openWith(event.key);
    }
  };

  return (
    <Popover.Root
      modal
      open={open}
      onOpenChange={(next) => {
        if (next) setSeed("");
        setOpen(next);
      }}
    >
      {/* The width and any margin the caller asks for belong to this box; the panel is never sized by it. */}
      <div className={cn("relative", className)}>
        <Popover.Trigger asChild>
          <button
            ref={triggerRef}
            id={id}
            type="button"
            disabled={disabled}
            aria-label={label ? `${label}: ${hasValue ? text : "none chosen"}` : undefined}
            aria-labelledby={!label && fieldLabelId ? `${fieldLabelId} ${valueId}` : undefined}
            onKeyDown={onTriggerKey}
            className={cn(controlClass, "flex items-center gap-2 text-left", !hasValue && "text-ink-subtle")}
          >
            {/* The full name gives way first: the abbreviation is short and is what people say. */}
            <span id={valueId} className="flex min-w-0 flex-1 items-baseline gap-2">
              <span className="truncate">{text}</span>
              {selected?.short && <span className="shrink-0 text-sm text-ink-muted">{selected.short}</span>}
            </span>
            <ChevronDown className="size-4 shrink-0 text-ink-muted" aria-hidden />
          </button>
        </Popover.Trigger>
        {required && !disabled && (
          <input
            tabIndex={-1}
            aria-hidden="true"
            required
            value={value}
            onChange={() => {}}
            onFocus={() => triggerRef.current?.focus()}
            className="pointer-events-none absolute inset-0 size-full opacity-0"
          />
        )}
      </div>
      <Popover.Portal>
        <Popover.Content
          side="bottom"
          align="start"
          sideOffset={4}
          collisionPadding={8}
          aria-label={`Choose a ${base.noun}`}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            searchRef.current?.focus();
          }}
          style={{
            width: "max(var(--radix-popover-trigger-width), min(28rem, calc(100vw - 1rem)))",
            maxHeight: "var(--radix-popover-content-available-height)",
          }}
          className={cn(
            "z-[70] flex origin-[var(--radix-popover-content-transform-origin)] flex-col overflow-hidden",
            "rounded-card border border-line bg-surface-raised text-ink shadow-xl",
            menuMotionClass,
          )}
        >
          <PickerPanel
            {...base}
            surface="bg-surface-raised"
            selected={selectedSet}
            allLabel={allLabel}
            showImages={showImages}
            initialQuery={seed}
            inputRef={searchRef}
            listClassName="max-h-72"
            onPick={(next) => {
              onChange(next);
              setOpen(false);
            }}
          />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/**
 * Several choices from a long list, with the panel always open (a popover that stays open while people tick
 * things is a trap). What is chosen shows above it as removable chips, by abbreviation when there is one.
 */
export function MultiPicker({
  values,
  onChange,
  label,
  className,
  ...base
}: PickerBaseProps & {
  values: string[];
  onChange: (values: string[]) => void;
  /** Names the group of choices for assistive technology ("Committees"). */
  label: string;
}) {
  const selected = useMemo(() => new Set(values), [values]);
  const byValue = useMemo(() => new Map(base.options.map((o) => [o.value, o])), [base.options]);
  const toggle = (value: string) =>
    onChange(selected.has(value) ? values.filter((v) => v !== value) : [...values, value]);

  return (
    <div role="group" aria-label={label} className={className}>
      <div className="mb-2 flex min-h-8 items-center justify-between gap-2">
        <p aria-live="polite" className="text-sm text-ink-muted">
          {values.length === 0 ? "None chosen" : `${values.length} chosen`}
        </p>
        {values.length > 0 && (
          <Button variant="ghost" size="sm" onClick={() => onChange([])}>
            Clear all
          </Button>
        )}
      </div>
      {values.length > 0 && (
        <ul className="mb-2 flex flex-wrap gap-1.5">
          {values.map((value) => {
            const option = byValue.get(value);
            const full = option?.label ?? value;
            return (
              <li key={value}>
                <button
                  type="button"
                  onClick={() => toggle(value)}
                  aria-label={`Remove ${full}`}
                  title={full}
                  className="inline-flex items-center gap-1.5 rounded-full bg-tone-blue py-1 pr-2 pl-3 text-sm font-medium text-tone-blue-ink hover:underline"
                >
                  {option?.short ?? full}
                  <X className="size-3.5" aria-hidden />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <PickerPanel
        {...base}
        multiple
        surface="bg-surface"
        className="rounded-lg border border-line-strong"
        selected={selected}
        listClassName="max-h-60"
        onPick={toggle}
      />
    </div>
  );
}
