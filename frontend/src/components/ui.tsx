import * as Dialog from "@radix-ui/react-dialog";
import { clsx, type ClassValue } from "clsx";
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  LoaderCircle,
  Search,
  TriangleAlert,
  X,
} from "lucide-react";
import {
  Children,
  createContext,
  forwardRef,
  useCallback,
  useContext,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
import { Link } from "react-router-dom";
import { twMerge } from "tailwind-merge";

/** Join class names; when two utilities conflict (w-full vs w-56) the later one wins. */
export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));

// --- Buttons -------------------------------------------------------------------------------------
type ButtonVariant = "primary" | "secondary" | "danger" | "ghost";

const buttonBase =
  "inline-flex items-center justify-center gap-2 rounded-lg text-center font-medium " +
  "transition-[color,background-color,border-color,scale] duration-150 active:scale-[0.97] " +
  "disabled:cursor-not-allowed disabled:opacity-50 disabled:active:scale-100";
const buttonVariants: Record<ButtonVariant, string> = {
  primary: "bg-brand-solid text-on-brand hover:bg-brand-solid-hover",
  secondary: "border border-line-strong bg-surface text-ink hover:bg-surface-hover",
  danger: "bg-danger-solid text-on-danger hover:bg-danger-solid-hover",
  ghost: "text-brand hover:bg-surface-hover",
};
// A finger needs a bigger target than a pointer: 44px for a button on its own, 36px for one in a row.
const buttonSizes = {
  sm: "px-3 py-1.5 text-sm pointer-coarse:min-h-[36px]",
  md: "px-4 py-2 pointer-coarse:min-h-[44px]",
};

export function buttonClass(variant: ButtonVariant = "primary", size: "sm" | "md" = "md") {
  return cn(buttonBase, buttonVariants[variant], buttonSizes[size]);
}

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: "sm" | "md";
  loading?: boolean;
}

export function Button({
  variant = "primary",
  size = "md",
  loading,
  disabled,
  className,
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={cn(buttonClass(variant, size), className)}
      {...rest}
    >
      {loading && <LoaderCircle className="size-4 animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

export function LinkButton({
  to,
  variant = "primary",
  size = "md",
  children,
}: {
  to: string;
  variant?: ButtonVariant;
  size?: "sm" | "md";
  children: ReactNode;
}) {
  return (
    <Link to={to} className={buttonClass(variant, size)}>
      {children}
    </Link>
  );
}

// --- Form controls -------------------------------------------------------------------------------
export const controlClass =
  "w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-ink placeholder:text-ink-subtle " +
  "focus-visible:border-brand disabled:bg-surface-sunken disabled:text-ink-muted pointer-coarse:min-h-[44px]";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...rest },
  ref,
) {
  return <input ref={ref} className={cn(controlClass, className)} {...rest} />;
});

/** A native select with the same chevron as the pickers. `className` goes on the box around it. */
export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Select(
  { className, children, ...rest },
  ref,
) {
  return (
    <span className={cn("relative block w-full", className)}>
      <select ref={ref} className={cn(controlClass, "appearance-none pr-9")} {...rest}>
        {children}
      </select>
      <ChevronDown
        className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-ink-muted"
        aria-hidden
      />
    </span>
  );
});

/** The search box above a list: it takes the width that is left beside the filters. */
export function SearchInput({
  label,
  className,
  ...rest
}: { label: string } & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div className={cn("relative min-w-[min(14rem,100%)] flex-1", className)}>
      <Search
        className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-muted"
        aria-hidden
      />
      <Input type="search" aria-label={label} className="pl-9" {...rest} />
    </div>
  );
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea({ className, rows = 3, ...rest }, ref) {
    return <textarea ref={ref} rows={rows} className={cn(controlClass, className)} {...rest} />;
  },
);

/**
 * The id of the visible label of the `Field` a control is in. A control that is a button (`Combobox`) is
 * named by its label only, which would leave its value unspoken, so it names itself from the label and the
 * value together (`aria-labelledby`).
 */
export const FieldLabelContext = createContext<string | undefined>(undefined);

/** A labelled control. The label wraps the control, so they are associated without ids. */
export function Field({
  label,
  hint,
  error,
  required,
  className,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  required?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const labelId = useId();
  return (
    <label className={cn("block", className)}>
      <span id={labelId} className="mb-1 block text-sm font-medium text-ink">
        {label}
        {required && (
          <span className="text-danger" aria-hidden>
            {" "}
            *
          </span>
        )}
      </span>
      <FieldLabelContext.Provider value={labelId}>{children}</FieldLabelContext.Provider>
      {hint && !error && <span className="mt-1 block text-xs text-ink-muted">{hint}</span>}
      {error && (
        <span role="alert" className="mt-1 block text-xs text-danger">
          {error}
        </span>
      )}
    </label>
  );
}

export function Checkbox({
  label,
  description,
  ...rest
}: { label: string; description?: string } & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className="flex items-start gap-3">
      <input
        id={id}
        type="checkbox"
        className="mt-1 size-4 shrink-0 rounded border-line-strong accent-brand"
        {...rest}
      />
      <label htmlFor={id} className="cursor-pointer">
        <span className="block font-medium">{label}</span>
        {description && <span className="block text-sm text-ink-muted">{description}</span>}
      </label>
    </div>
  );
}

// --- Surfaces ------------------------------------------------------------------------------------
export function Card({
  className,
  children,
  padded = true,
}: {
  className?: string;
  children: ReactNode;
  padded?: boolean;
}) {
  return (
    <div className={cn("rounded-card border border-line bg-surface shadow-card", padded && "p-5", className)}>
      {children}
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
  record = false,
}: {
  title: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
  /** The title names one record, so it is set as written instead of in upper case. */
  record?: boolean;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className={record ? "record-title" : "page-title"}>{title}</h1>
        {subtitle && <p className="mt-1 text-ink-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

/** The status tones: each is a tint with its own readable text colour, in both themes. */
export type Tone = "neutral" | "blue" | "yellow" | "sky" | "teal" | "red" | "coral";
export const toneClass: Record<Tone, string> = {
  neutral: "bg-tone-neutral text-tone-neutral-ink",
  blue: "bg-tone-blue text-tone-blue-ink",
  yellow: "bg-tone-yellow text-tone-yellow-ink",
  sky: "bg-tone-sky text-tone-sky-ink",
  teal: "bg-tone-teal text-tone-teal-ink",
  red: "bg-tone-red text-tone-red-ink",
  coral: "bg-tone-coral text-tone-coral-ink",
};

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap",
        toneClass[tone],
      )}
    >
      {children}
    </span>
  );
}

/**
 * A tinted message above a page's content. `warning` is "something is pending", `alert` is "this needs
 * action now" (an overdue loan), `danger` is a rejection with the reason underneath. The colours are
 * tokens, so each one reads in both themes. Give it `role="alert"` only when it appears because of
 * something the person has not yet acted on.
 */
type NoticeTone = "warning" | "alert" | "danger";
const noticeClass: Record<NoticeTone, string> = {
  warning: "border-tone-yellow-ink/25 bg-tone-yellow text-tone-yellow-ink",
  alert: "border-tone-coral-line bg-tone-coral text-tone-coral-ink",
  danger: "border-danger-line bg-danger-tint text-ink",
};

export function Notice({
  tone,
  title,
  role,
  className,
  children,
}: {
  tone: NoticeTone;
  title?: string;
  role?: "alert" | "status";
  className?: string;
  children: ReactNode;
}) {
  return (
    <div role={role} className={cn("rounded-lg border px-4 py-3", noticeClass[tone], className)}>
      {title && (
        <p className={cn("mb-1 text-xs font-semibold", tone === "danger" && "text-danger")}>{title}</p>
      )}
      {children}
    </div>
  );
}

// --- States --------------------------------------------------------------------------------------
export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center justify-center gap-2 py-12 text-ink-muted">
      <LoaderCircle className="size-5 animate-spin" aria-hidden />
      <span>{label}…</span>
    </div>
  );
}

/** Rows that are on their way, in the shape of a list, so the page does not jump when they arrive. */
export function ListSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div role="status" className="divide-y divide-line">
      <span className="sr-only">Loading…</span>
      {Array.from({ length: rows }, (_, row) => (
        <div key={row} aria-hidden className="flex animate-pulse items-center gap-4 px-4 py-4">
          <span className="size-9 shrink-0 rounded-lg bg-surface-hover" />
          <span className="flex-1 space-y-2">
            <span className="block h-3 w-2/5 rounded-full bg-surface-hover" />
            <span className="block h-2.5 w-1/4 rounded-full bg-surface-hover" />
          </span>
          <span className="h-3 w-16 rounded-full bg-surface-hover" />
        </div>
      ))}
    </div>
  );
}

export function ErrorNote({ error, className }: { error: unknown; className?: string }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-2 rounded-lg border border-danger-line bg-danger-tint px-3 py-2 text-danger",
        className,
      )}
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span>{message}</span>
    </div>
  );
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="px-6 py-10 text-center">
      <p className="font-semibold">{title}</p>
      {children && <p className="mx-auto mt-1 max-w-md text-ink-muted">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

/** Shows a spinner, an error or the children, depending on the query's state. */
export function QueryGate({
  query,
  children,
}: {
  query: { isPending: boolean; isError: boolean; error: unknown };
  children: ReactNode;
}) {
  if (query.isPending) return <Spinner />;
  if (query.isError) return <ErrorNote error={query.error} />;
  return <>{children}</>;
}

/** A labelled value in a details panel. Hidden when there is nothing to show (null, false or ""). */
export function Detail({ label, children }: { label: string; children: ReactNode }) {
  const shown = Children.toArray(children).filter((child) => child !== "");
  if (shown.length === 0) return null;
  return (
    <div>
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="mt-0.5 [overflow-wrap:anywhere] whitespace-pre-line">{shown}</dd>
    </div>
  );
}

// --- Tables --------------------------------------------------------------------------------------
/** Where a list stops being rows and becomes a table: `lg` for the tables with many columns. */
type TableFrom = "md" | "lg";
const rowsOnly: Record<TableFrom, string> = { md: "md:hidden", lg: "lg:hidden" };
const tableOnly: Record<TableFrom, string> = { md: "max-md:hidden", lg: "max-lg:hidden" };

/** `from` hides the table on a narrower screen, where `Rows` with the same `from` shows the list instead. */
export function Table({
  children,
  className,
  from,
}: {
  children: ReactNode;
  className?: string;
  from?: TableFrom;
}) {
  return (
    // `relative` keeps a visually hidden label inside the scrolling box, so it cannot widen the page.
    <div className={cn("relative overflow-x-auto", from && tableOnly[from])}>
      <table className={cn("w-full border-collapse text-left", className)}>{children}</table>
    </div>
  );
}

/**
 * A list as rows, for a screen too narrow for its table: a table there runs off the side and hides the
 * column a person came for. Give it the same `from` as the `Table` beside it.
 */
export function Rows({ children, from = "md" }: { children: ReactNode; from?: TableFrom }) {
  return <ul className={cn("divide-y divide-line", rowsOnly[from])}>{children}</ul>;
}

/** One row. With `to` the whole row is the link, so there is nothing small to aim at. */
export function Row({ to, leading, children }: { to?: string; leading?: ReactNode; children: ReactNode }) {
  const inside = (
    <>
      {leading}
      <div className="min-w-0 flex-1">{children}</div>
    </>
  );
  return (
    <li>
      {to ? (
        <Link
          to={to}
          className="flex gap-3 px-4 py-3 focus-visible:-outline-offset-2 active:bg-surface-hover"
        >
          {inside}
        </Link>
      ) : (
        <div className="flex gap-3 px-4 py-3">{inside}</div>
      )}
    </li>
  );
}

/** The first line of a row: what it is on the left, its status or key number on the right. */
export function RowHeading({ title, aside }: { title: ReactNode; aside?: ReactNode }) {
  return (
    // The aside drops to a line of its own when there is no room beside the title.
    <div className="flex flex-wrap items-start justify-between gap-x-3">
      <span className="min-w-0 flex-1 basis-32 font-semibold">{title}</span>
      {aside && <span className="ml-auto">{aside}</span>}
    </div>
  );
}

export function Th({
  children,
  className,
  align,
}: {
  children?: ReactNode;
  className?: string;
  align?: "right";
}) {
  return (
    <th
      scope="col"
      className={cn(
        "border-b border-line bg-surface-sunken px-4 py-2.5 text-xs font-semibold text-ink-muted",
        align === "right" && "text-right",
        className,
      )}
    >
      {/* A column of buttons has no visible heading, but it still needs a name. */}
      {children ?? <span className="sr-only">Actions</span>}
    </th>
  );
}

export function Td({
  children,
  className,
  align,
  colSpan,
}: {
  children?: ReactNode;
  className?: string;
  align?: "right";
  colSpan?: number;
}) {
  return (
    <td
      colSpan={colSpan}
      className={cn("border-b border-line px-4 py-3 align-top", align === "right" && "text-right", className)}
    >
      {children}
    </td>
  );
}

export function Pagination({
  page,
  count,
  pageSize,
  onPage,
}: {
  page: number;
  count: number;
  pageSize: number;
  onPage: (page: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(count / pageSize));
  if (count <= pageSize) return null;
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, count);
  return (
    <nav aria-label="Pagination" className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
      <p className="text-sm text-ink-muted">
        {first}-{last} of {count}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          <ChevronLeft className="size-4" aria-hidden /> Previous
        </Button>
        <span className="text-sm text-ink-muted">
          Page {page} of {pages}
        </span>
        <Button variant="secondary" size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          Next <ChevronRight className="size-4" aria-hidden />
        </Button>
      </div>
    </nav>
  );
}

/**
 * Tabs whose selection lives in the URL (the caller owns the state), so a tab can be linked to. They stay on
 * one line and scroll sideways when they do not fit, and the marker slides to the one chosen.
 */
export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
  id,
}: {
  /**
   * For a page that draws a `TabPanel` for each tab (with the same `id`): each tab then says which panel it
   * controls.
   */
  id?: string;
  tabs: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (value: T) => void;
  label: string;
}) {
  const list = useRef<HTMLDivElement>(null);
  const [marker, setMarker] = useState<{ left: number; width: number } | null>(null);

  useLayoutEffect(() => {
    const strip = list.current;
    const active = strip?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!strip || !active) return;
    const measure = () => {
      setMarker({ left: active.offsetLeft, width: active.offsetWidth });
      // Bring the chosen tab into the strip without moving the page.
      const past = active.offsetLeft + active.offsetWidth - (strip.scrollLeft + strip.clientWidth);
      if (past > 0) strip.scrollLeft += past;
      else if (active.offsetLeft < strip.scrollLeft) strip.scrollLeft = active.offsetLeft;
    };
    measure();
    // A web font arriving or a larger text size changes where the tab is.
    void document.fonts.ready.then(measure);
    const observer = new ResizeObserver(measure);
    observer.observe(active);
    observer.observe(strip);
    return () => observer.disconnect();
  }, [value, tabs.length]);

  return (
    <div
      ref={list}
      role="tablist"
      aria-label={label}
      className="relative mb-4 flex [scrollbar-width:none] gap-1 overflow-x-auto border-b border-line"
    >
      {tabs.map((tab) => {
        const active = tab.value === value;
        return (
          <button
            key={tab.value}
            role="tab"
            type="button"
            id={id && `${id}-tab-${tab.value}`}
            aria-controls={id && `${id}-panel-${tab.value}`}
            aria-selected={active}
            onClick={() => onChange(tab.value)}
            className={cn(
              "shrink-0 px-4 py-2 font-medium whitespace-nowrap transition-colors pointer-coarse:min-h-[44px]",
              "focus-visible:-outline-offset-2",
              active ? "text-brand" : "text-ink-muted hover:text-brand",
            )}
          >
            {tab.label}
            {tab.count !== undefined && (
              <span className="ml-2 rounded-full bg-surface-hover px-2 py-0.5 text-xs">{tab.count}</span>
            )}
          </button>
        );
      })}
      {marker && (
        <span
          aria-hidden
          className="absolute bottom-0 h-0.5 rounded-full bg-accent transition-[left,width] duration-300 ease-settle"
          style={marker}
        />
      )}
    </div>
  );
}

/**
 * What one tab of a `Tabs` with the same `id` shows. Every panel stays on the page and the others are hidden,
 * so something half done in one (an unsaved name, a Telegram link waiting for its code) survives a look at
 * another.
 */
export function TabPanel({
  id,
  value,
  current,
  children,
}: {
  id: string;
  value: string;
  current: string;
  children: ReactNode;
}) {
  return (
    <div
      id={`${id}-panel-${value}`}
      role="tabpanel"
      aria-labelledby={`${id}-tab-${value}`}
      hidden={value !== current}
      className="space-y-4"
    >
      {children}
    </div>
  );
}

// --- Dialog --------------------------------------------------------------------------------------
/**
 * Radix puts focus back on a `Dialog.Trigger` when a dialog closes. This app opens dialogs from state
 * (a button sets `open`), so there is no trigger and focus would drop to the top of the page, which
 * loses a keyboard user's place. Spread the result onto `Dialog.Content`: it remembers the element
 * that had focus as the dialog opened and returns focus there on close (unless it has since gone).
 *
 * Radix also moves focus into a dialog as it opens, to its first tabbable element. In `Modal` that is the
 * Close button (it comes before the content), which is rarely where a person wants to start. Pass
 * `initialFocus`, a ref to the control that should have focus instead (and not `autoFocus`: see
 * frontend/AGENTS.md): it is focused as the dialog opens, and a text field has its text selected, ready to be
 * replaced or edited. A ref that is empty leaves Radix's choice alone.
 */
export function useRestoreFocus(initialFocus?: { current: HTMLElement | null }) {
  const opener = useRef<HTMLElement | null>(null);
  return {
    onOpenAutoFocus: (event: Event) => {
      // Read before anything moves focus: this is the element that opened the dialog.
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      const target = initialFocus?.current;
      if (!target) return;
      event.preventDefault(); // Radix would otherwise move focus to the first tabbable element
      target.focus();
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) target.select();
    },
    onCloseAutoFocus: (event: Event) => {
      event.preventDefault();
      if (opener.current?.isConnected) opener.current.focus();
    },
  };
}

/** What a floating surface does as it opens and closes (Radix sets `data-state` and waits for the end). */
export const overlayClass =
  "fixed inset-0 z-40 bg-scrim data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in";
export const menuMotionClass = "data-[state=closed]:animate-menu-out data-[state=open]:animate-menu-in";

export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  wide,
  closeOnOutsideClick = true,
  initialFocus,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  /** `true` for a form of two columns; `"xl"` for one that holds a table. */
  wide?: boolean | "xl";
  /** False for a dialog showing something that cannot be shown again: a stray click outside must not lose it. Escape and the Close button still close it. */
  closeOnOutsideClick?: boolean;
  /** A ref to the control that gets focus as the dialog opens, instead of the Close button (see `useRestoreFocus`). */
  initialFocus?: { current: HTMLElement | null };
}) {
  const restoreFocus = useRestoreFocus(initialFocus);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className={overlayClass} />
        <Dialog.Content
          {...restoreFocus}
          onInteractOutside={closeOnOutsideClick ? undefined : (event) => event.preventDefault()}
          className={cn(
            // On a phone it is a sheet from the bottom edge, within reach of a thumb; from `sm` a dialog
            // in the middle of the screen.
            "fixed inset-x-0 bottom-0 z-50 max-h-[92dvh] overflow-y-auto rounded-t-2xl",
            "border border-line bg-surface-raised p-5 text-ink shadow-xl",
            "data-[state=closed]:animate-sheet-out data-[state=open]:animate-sheet-in",
            "sm:inset-x-auto sm:top-1/2 sm:bottom-auto sm:left-1/2 sm:max-h-[90vh] sm:w-[calc(100vw-2rem)]",
            "sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-card sm:p-6",
            "sm:data-[state=closed]:animate-dialog-out sm:data-[state=open]:animate-dialog-in",
            wide === "xl" ? "sm:max-w-4xl" : wide ? "sm:max-w-2xl" : "sm:max-w-lg",
          )}
        >
          <div className="mb-4 flex items-start justify-between gap-4">
            <div>
              <Dialog.Title className="section-title">{title}</Dialog.Title>
              {description ? (
                <Dialog.Description className="mt-1 text-ink-muted">{description}</Dialog.Description>
              ) : (
                <Dialog.Description className="sr-only">{title}</Dialog.Description>
              )}
            </div>
            <Dialog.Close
              aria-label="Close"
              className="rounded-lg p-1 text-ink-muted hover:bg-surface-hover hover:text-brand pointer-coarse:p-2.5"
            >
              <X className="size-5" aria-hidden />
            </Dialog.Close>
          </div>
          <div className="space-y-4">{children}</div>
          {/* Stacked on a phone with the main action on top; in a row, on the right, from `sm`. */}
          {footer && (
            <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:flex-wrap sm:justify-end">
              {footer}
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/**
 * A yes/no question in the app’s own dialog (never the browser’s). `error` shows a failed attempt.
 * `cancelLabel` is the button that backs out (default "Keep it"); say what it keeps when that is not obvious.
 */
export function ConfirmDialog({
  title,
  description,
  confirmLabel,
  cancelLabel = "Keep it",
  onConfirm,
  onClose,
  loading,
  error,
}: {
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel?: string;
  onConfirm: () => void;
  onClose: () => void;
  loading?: boolean;
  error?: unknown;
}) {
  return (
    <Modal
      open
      onOpenChange={(next) => !next && onClose()}
      title={title}
      description={description}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {cancelLabel}
          </Button>
          <Button variant="danger" loading={loading} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <ErrorNote error={error} />
    </Modal>
  );
}

// --- Toasts --------------------------------------------------------------------------------------
type ToastTone = "success" | "error";
interface ToastItem {
  id: number;
  tone: ToastTone;
  message: string;
  /** On its way out: it is drawn a moment longer so that it can be seen to leave. */
  leaving?: boolean;
}
const TOAST_MS = 5000;
const TOAST_EXIT_MS = 200;
const ToastContext = createContext<(tone: ToastTone, message: string) => void>(() => {});

export function useToast() {
  const push = useContext(ToastContext);
  return {
    success: (message: string) => push("success", message),
    error: (message: string) => push("error", message),
  };
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const push = useCallback((tone: ToastTone, message: string) => {
    const id = Date.now() + Math.random();
    setToasts((current) => [...current, { id, tone, message }]);
    window.setTimeout(
      () => setToasts((current) => current.map((t) => (t.id === id ? { ...t, leaving: true } : t))),
      TOAST_MS,
    );
    window.setTimeout(
      () => setToasts((current) => current.filter((t) => t.id !== id)),
      TOAST_MS + TOAST_EXIT_MS,
    );
  }, []);

  return (
    <ToastContext.Provider value={push}>
      {children}
      <div
        aria-live="polite"
        // Above the tab bar, on screens that have one.
        className="pointer-events-none fixed right-4 bottom-4 z-[60] flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2 max-lg:bottom-[76px]"
      >
        {toasts.map((toast) => (
          <div
            key={toast.id}
            role={toast.tone === "error" ? "alert" : "status"}
            className={cn(
              "pointer-events-auto flex items-start gap-2 rounded-lg px-4 py-3 shadow-lg",
              toast.leaving ? "animate-toast-out" : "animate-toast-in",
              toast.tone === "error" ? "bg-danger-solid text-on-danger" : "bg-brand-solid text-on-brand",
            )}
          >
            {toast.tone === "error" ? (
              <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
            ) : (
              <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden />
            )}
            <span>{toast.message}</span>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
