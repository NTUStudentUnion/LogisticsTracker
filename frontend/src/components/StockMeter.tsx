import type { StockKey, StockPart } from "@/lib/stock";
import { cn } from "./ui";

const FILL: Record<StockKey, string> = {
  available: "bg-meter-available",
  reserved: "bg-meter-reserved",
  out: "bg-meter-out",
  damaged: "bg-meter-damaged",
};

/** The colour of a part, beside its name and number in the list that goes with the bar. */
export function StockSwatch({ part }: { part: StockKey }) {
  return <span aria-hidden className={cn("size-3 shrink-0 rounded-sm", FILL[part])} />;
}

/**
 * One whole split into its parts, drawn once as the page opens. It is a picture of the numbers listed with
 * it (`StockSwatch`), so it is hidden from screen readers and never stands alone.
 */
export function StockMeter({ parts, className }: { parts: StockPart[]; className?: string }) {
  const shown = parts.filter((part) => part.value > 0);
  return (
    <div aria-hidden className={cn("h-3 overflow-hidden rounded-full bg-surface-hover", className)}>
      {/* The gaps between the parts show the card behind them. */}
      {shown.length > 0 && (
        <div className="flex h-full origin-left animate-grow-across gap-0.5 bg-surface">
          {shown.map((part) => (
            <span
              key={part.key}
              className={cn("min-w-1 basis-0", FILL[part.key])}
              style={{ flexGrow: part.value }}
            />
          ))}
        </div>
      )}
    </div>
  );
}
