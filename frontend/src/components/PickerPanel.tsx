import { Check, Search, X } from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type RefObject,
} from "react";
import { ItemThumb } from "@/components/ItemThumb";
import { cn, toneClass } from "@/components/ui";
import {
  buildView,
  countByGroup,
  fold,
  groupsFor,
  moveActive,
  moveChip,
  resultsAnnouncement,
  scrollToReveal,
  settleActive,
  type PickerGroup,
  type PickerOption,
  type PickerTone,
} from "@/lib/picker";

/** A small coloured marker beside a group's name. The name is always written too: colour is never the only cue. */
const dotClass: Record<PickerTone, string> = {
  neutral: "bg-tone-neutral-ink",
  blue: "bg-tone-blue-ink",
  yellow: "bg-tone-yellow-ink",
  sky: "bg-tone-sky-ink",
  teal: "bg-tone-teal-ink",
  red: "bg-tone-red-ink",
  coral: "bg-tone-coral-ink",
};

const Dot = ({ tone }: { tone?: PickerTone }) =>
  tone ? <span aria-hidden className={cn("size-2 shrink-0 rounded-full", dotClass[tone])} /> : null;

export interface PickerPanelProps {
  options: PickerOption[];
  /** The categories, in the order they are shown (only those with an option appear). */
  groups: readonly PickerGroup[];
  /** What one option is called, singular ("committee"): used in the search box, the empty state and announcements. */
  noun: string;
  /** What a category is called ("division", "room"). */
  groupNoun: string;
  searchPlaceholder?: string;
  /** The values already chosen. */
  selected: ReadonlySet<string>;
  /** Several can be chosen: the list stays open and each row says whether it is chosen. */
  multiple?: boolean;
  /** Adds a first row, "All committees", that chooses the empty value (a filter's way back to everything). */
  allLabel?: string;
  /** Show each option's photo (`PickerOption.image`) beside it. */
  showImages?: boolean;
  initialQuery?: string;
  /** Lets the parent focus the search box when it opens. */
  inputRef?: RefObject<HTMLInputElement | null>;
  onPick: (value: string) => void;
  /** The background this sits on, for the sticky headings to match, as a class (`bg-surface-raised`). */
  surface: string;
  className?: string;
  /** A class that caps the height of the list. */
  listClassName?: string;
}

/**
 * The search box, the category chips and the list of a picker. It holds no choice of its own: it tells its
 * parent which value was picked (`onPick`), so the same panel serves a popover (`Combobox`) and a list
 * that is always open (`MultiPicker`).
 *
 * Browsing shows every option under its category's heading. Typing, or choosing a category chip, shows one
 * flat list, best match first. Focus stays in the search box the whole time and the arrow keys move a
 * highlight through the list (`aria-activedescendant`), so a person can type, press Down and Enter.
 */
export function PickerPanel({
  options,
  groups,
  noun,
  groupNoun,
  searchPlaceholder,
  selected,
  multiple,
  allLabel,
  showImages,
  initialQuery = "",
  inputRef,
  onPick,
  surface,
  className,
  listClassName,
}: PickerPanelProps) {
  const uid = useId();
  const localInput = useRef<HTMLInputElement>(null);
  const input = inputRef ?? localInput;
  const listRef = useRef<HTMLDivElement>(null);
  const chipRefs = useRef(new Map<string, HTMLButtonElement>());

  const [query, setQuery] = useState(initialQuery);
  const [group, setGroup] = useState<string | null>(null);
  const [active, setActive] = useState<string | null>(() => [...selected][0] ?? null);
  const [byKeyboard, setByKeyboard] = useState(false);

  const present = useMemo(() => groupsFor(options, groups), [options, groups]);
  const view = useMemo(() => buildView(options, present, query, group), [options, present, query, group]);
  const counts = useMemo(() => countByGroup(options, query), [options, query]);
  const total = [...counts.values()].reduce((sum, n) => sum + n, 0);

  const showAll = Boolean(allLabel) && !fold(query) && group === null;
  const shown = useMemo(
    () => (showAll ? [{ value: "", label: allLabel ?? "" }, ...view.shown] : view.shown),
    [showAll, allLabel, view.shown],
  );
  const ids = useMemo(() => new Map(shown.map((o, i) => [o.value, `${uid}-opt-${i}`])), [shown, uid]);
  const current = settleActive(shown, active);

  const groupOfValue = useMemo(() => new Map(present.map((g) => [g.value, g])), [present]);
  const naming = !view.grouped && group === null && present.length > 1; // a flat list needs to say where each is from
  const chips: (string | null)[] = [null, ...present.map((g) => g.value)];
  const chipsShown = present.length > 1;

  // Keep the highlighted row in view as the arrow keys move it.
  useEffect(() => {
    const list = listRef.current;
    const row = current === null ? null : document.getElementById(ids.get(current) ?? "");
    if (!list || !row) return;
    const cover = list.querySelector<HTMLElement>("[data-cover]")?.offsetHeight ?? 0;
    const to = scrollToReveal(
      { top: row.offsetTop, height: row.offsetHeight },
      { scrollTop: list.scrollTop, height: list.clientHeight },
      cover,
    );
    if (to !== null) list.scrollTop = to;
  }, [current, ids]);

  const pick = (option: PickerOption) => {
    if (option.disabled) return;
    setActive(option.value);
    onPick(option.value);
  };

  const onSearchKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setByKeyboard(true);
      setActive(moveActive(shown, current, event.key === "ArrowDown" ? "next" : "prev"));
    } else if (event.key === "Enter") {
      event.preventDefault(); // never submit the form behind a picker
      const option = shown.find((o) => o.value === current);
      if (option) pick(option);
    }
  };

  const chooseGroup = (value: string | null) => {
    setGroup(value);
    setActive(null);
  };

  const onChipKey = (event: KeyboardEvent<HTMLButtonElement>) => {
    const step =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? 1
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? -1
          : event.key === "Home"
            ? "first"
            : event.key === "End"
              ? "last"
              : null;
    if (step === null) return;
    event.preventDefault();
    const next = moveChip(chips, group, step);
    chooseGroup(next);
    chipRefs.current.get(next ?? "")?.focus();
  };

  const pinnedTitle = `Your ${noun}s`;

  // `inPinnedSection`: the row sits under "Your committees", so it says which division it is in, as a row in a
  // flat list does. In a flat list a pinned row says it is the person's own, as the list no longer has a heading.
  const renderRow = (option: PickerOption, inPinnedSection = false) => {
    const isCurrent = option.value === current;
    const isSelected = selected.has(option.value);
    const groupInfo = naming || inPinnedSection ? groupOfValue.get(option.group ?? "") : undefined;
    const marked = view.marksPinned && option.pinned && !inPinnedSection;
    const note = option.disabledNote ?? option.detail;
    return (
      <div
        key={option.value}
        id={ids.get(option.value)}
        role="option"
        aria-selected={isSelected}
        aria-disabled={option.disabled || undefined}
        onMouseDown={(event) => event.preventDefault()} // keep focus in the search box
        onMouseMove={() => {
          if (!option.disabled && (!isCurrent || byKeyboard)) {
            setByKeyboard(false);
            setActive(option.value);
          }
        }}
        onClick={() => pick(option)}
        className={cn(
          "flex items-center gap-3 rounded-lg px-3 py-2",
          option.disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer",
          isCurrent && "bg-surface-hover",
          isCurrent && byKeyboard && "ring-2 ring-focus ring-inset",
        )}
      >
        {showImages && <ItemThumb src={option.image} name="" size="sm" />}
        <span className="min-w-0 flex-1">
          <span className={cn("line-clamp-2 break-words", isSelected && "font-semibold")}>
            {option.label}
          </span>
          {(note || groupInfo || marked) && (
            <span className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs text-ink-muted">
              {note && <span>{note}</span>}
              {groupInfo && (
                <span className="inline-flex items-center gap-1.5">
                  <Dot tone={groupInfo.tone} />
                  {groupInfo.label}
                </span>
              )}
              {marked && <span className="font-medium text-brand">Your {noun}</span>}
            </span>
          )}
        </span>
        {option.tag && (
          <span
            className={cn(
              "shrink-0 rounded-full px-2 py-0.5 text-xs font-medium",
              toneClass[option.tagTone ?? "neutral"],
            )}
          >
            {option.tag}
          </span>
        )}
        {option.short && !option.tag && (
          <span
            className={cn(
              "shrink-0 rounded-full px-2 py-0.5 text-xs font-medium",
              toneClass[option.tagTone ?? "neutral"],
            )}
          >
            {option.short}
          </span>
        )}
        {isSelected && <Check className="size-4 shrink-0 text-brand" aria-hidden />}
      </div>
    );
  };

  const emptyMessage = fold(query)
    ? `No ${noun}s match “${query.trim()}”${
        group !== null ? ` in ${groupOfValue.get(group)?.label ?? `this ${groupNoun}`}` : ""
      }.`
    : `No ${noun}s to choose from.`;

  return (
    <div className={cn("flex min-h-0 flex-col", surface, className)}>
      <div className="relative px-2 pt-2">
        <Search
          className="pointer-events-none absolute top-1/2 left-5 mt-1 size-4 -translate-y-1/2 text-ink-subtle"
          aria-hidden
        />
        <input
          ref={input}
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls={`${uid}-list`}
          aria-activedescendant={current === null ? undefined : ids.get(current)}
          aria-autocomplete="list"
          aria-label={searchPlaceholder ?? `Search ${noun}s`}
          autoComplete="off"
          spellCheck={false}
          placeholder={searchPlaceholder ?? `Search ${noun}s`}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setActive(null); // the best match is highlighted
            setByKeyboard(false);
          }}
          onKeyDown={onSearchKey}
          className="w-full rounded-lg border border-line-strong bg-surface py-2 pr-9 pl-9 text-ink placeholder:text-ink-subtle focus-visible:border-brand"
        />
        {query && (
          <button
            type="button"
            aria-label="Clear search"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              setQuery("");
              setActive(null);
              input.current?.focus();
            }}
            className="absolute top-1/2 right-3.5 mt-1 -translate-y-1/2 rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-brand"
          >
            <X className="size-4" aria-hidden />
          </button>
        )}
      </div>

      {chipsShown && (
        <div
          role="radiogroup"
          aria-label={`Show one ${groupNoun}`}
          className="flex flex-wrap gap-1.5 px-2 pt-2 pb-1"
        >
          {chips.map((value) => {
            const checked = value === group;
            const label = value === null ? "All" : (groupOfValue.get(value)?.label ?? value);
            const count = value === null ? total : (counts.get(value) ?? 0);
            return (
              <button
                key={value ?? "all"}
                ref={(node) => {
                  if (node) chipRefs.current.set(value ?? "", node);
                  else chipRefs.current.delete(value ?? "");
                }}
                type="button"
                role="radio"
                aria-checked={checked}
                tabIndex={checked ? 0 : -1}
                onKeyDown={onChipKey}
                onClick={(event: MouseEvent<HTMLButtonElement>) => {
                  chooseGroup(value);
                  if (event.detail > 0) input.current?.focus(); // a click: carry on typing
                }}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[13px] transition-colors",
                  checked
                    ? "border-brand-solid bg-brand-solid font-medium text-on-brand"
                    : "border-line-strong bg-surface text-ink hover:bg-surface-hover",
                  !checked && count === 0 && "text-ink-muted",
                )}
              >
                {label}
                <span className={cn("text-xs", checked ? "text-on-brand" : "text-ink-muted")}>
                  {count}
                  <span className="sr-only"> {count === 1 ? noun : `${noun}s`}</span>
                </span>
              </button>
            );
          })}
        </div>
      )}

      <div
        ref={listRef}
        id={`${uid}-list`}
        role="listbox"
        aria-multiselectable={multiple || undefined}
        aria-label={`${noun[0]?.toUpperCase() ?? ""}${noun.slice(1)}s`}
        className={cn(
          "relative mt-1 min-h-0 flex-1 overflow-y-auto overscroll-contain px-1 pb-1",
          "bg-inherit",
          listClassName,
        )}
      >
        {showAll && renderRow(shown[0]!)}
        {view.shown.length === 0 && !showAll ? (
          <div className="px-3 py-6 text-center">
            <p className="text-ink-muted">{emptyMessage}</p>
            {group !== null && (
              <button
                type="button"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => {
                  chooseGroup(null);
                  input.current?.focus();
                }}
                className="mt-2 rounded-lg px-2 py-1 font-medium text-brand underline hover:bg-surface-hover"
              >
                Search every {groupNoun}
              </button>
            )}
          </div>
        ) : (
          view.sections.map((section, index) =>
            section.group || section.pinned ? (
              <div
                key={section.pinned ? "pinned" : section.group?.value}
                role="group"
                aria-labelledby={`${uid}-g-${index}`}
                className={cn("bg-inherit", index > 0 && "mt-1")}
              >
                <div
                  id={`${uid}-g-${index}`}
                  data-cover
                  className={cn(
                    "sticky top-0 z-10 flex items-center gap-2 bg-inherit px-3 py-1.5 text-xs font-semibold",
                    section.pinned ? "text-brand" : "text-ink-muted",
                  )}
                >
                  {!section.pinned && <Dot tone={section.group?.tone} />}
                  {section.pinned ? pinnedTitle : section.group?.label}
                  <span className="font-normal">{section.options.length}</span>
                </div>
                {section.options.map((option) => renderRow(option, section.pinned))}
              </div>
            ) : (
              <div key="flat" role="presentation">
                {section.options.map((option) => renderRow(option))}
              </div>
            ),
          )
        )}
      </div>

      <div role="status" aria-live="polite" className="sr-only">
        {resultsAnnouncement(view.shown.length, noun, query)}
      </div>
    </div>
  );
}
