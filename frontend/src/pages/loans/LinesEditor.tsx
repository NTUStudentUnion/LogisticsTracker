import { Plus, Trash2 } from "lucide-react";
import type { Item } from "@/api/types";
import { ItemThumb } from "@/components/ItemThumb";
import { Button, Input, Select } from "@/components/ui";

export interface LineDraft {
  /** Stable key for React; not sent to the API. */
  key: number;
  item: string;
  qty: string;
}

let nextKey = 1;
export function newLine(item = "", qty = "1"): LineDraft {
  return { key: nextKey++, item, qty };
}

/** The API shape of a set of drafts (blank rows are dropped). */
export function toLines(lines: LineDraft[]) {
  return lines
    .filter((line) => line.item)
    .map((line) => ({ item: Number(line.item), qty: Number(line.qty) }));
}

/**
 * Rows of (item, quantity). Each item option shows how many can still be promised, so people do not
 * ask for more than exists. `availableByItem` can add back what a loan being edited already holds.
 */
export function LinesEditor({
  lines,
  onChange,
  items,
  availableByItem,
}: {
  lines: LineDraft[];
  onChange: (lines: LineDraft[]) => void;
  items: Item[];
  availableByItem?: Record<number, number>;
}) {
  const update = (key: number, patch: Partial<LineDraft>) =>
    onChange(lines.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  const chosen = new Set(lines.map((line) => line.item));

  return (
    <fieldset>
      <legend className="mb-1 text-[13px] font-medium">
        Items <span className="text-danger">*</span>
      </legend>
      <div className="space-y-2">
        {lines.map((line, index) => {
          const item = items.find((candidate) => String(candidate.id) === line.item);
          const available = item ? (availableByItem?.[item.id] ?? item.available) : undefined;
          return (
            <div key={line.key} className="flex items-start gap-2">
              {/* Hidden on a phone, where the row has no room to spare: the name matters more there. */}
              <ItemThumb
                src={item?.cover}
                name={item?.name ?? ""}
                size="sm"
                className="hidden sm:inline-flex"
              />
              <Select
                aria-label={`Item ${index + 1}`}
                value={line.item}
                onChange={(event) => update(line.key, { item: event.target.value })}
                required
                className="min-w-0 flex-1"
              >
                <option value="">Choose an item…</option>
                {items.map((candidate) => {
                  const free = availableByItem?.[candidate.id] ?? candidate.available;
                  return (
                    <option
                      key={candidate.id}
                      value={candidate.id}
                      disabled={chosen.has(String(candidate.id)) && String(candidate.id) !== line.item}
                    >
                      {candidate.name} · {candidate.location_name} · {free} available
                    </option>
                  );
                })}
              </Select>
              <Input
                aria-label={`Quantity ${index + 1}`}
                type="number"
                min={1}
                max={available && available > 0 ? available : undefined}
                value={line.qty}
                onChange={(event) => update(line.key, { qty: event.target.value })}
                required
                className="w-24"
              />
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Remove item ${index + 1}`}
                disabled={lines.length === 1}
                onClick={() => onChange(lines.filter((candidate) => candidate.key !== line.key))}
              >
                <Trash2 className="size-4" aria-hidden />
              </Button>
            </div>
          );
        })}
      </div>
      <Button variant="secondary" size="sm" className="mt-2" onClick={() => onChange([...lines, newLine()])}>
        <Plus className="size-4" aria-hidden /> Add another item
      </Button>
    </fieldset>
  );
}
