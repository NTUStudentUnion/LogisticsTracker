import type { PickerGroup, PickerOption } from "./picker";

/** What the item picker needs of an `Item`. */
export interface ItemLike {
  id: number;
  name: string;
  owner_name: string;
  location: number;
  location_name: string;
  available: number;
  cover?: string | null;
}

const byName = (a: { label: string }, b: { label: string }) =>
  a.label.localeCompare(b.label, "en", { sensitivity: "base" });

/**
 * Equipment as picker options. Items have no category of their own, so the picker groups them by the
 * room they are kept in, which is how people look for them. The tag says how many can still be promised
 * (`availableByItem` can add back what a loan being edited already holds), and an item already on
 * another line of the same loan cannot be chosen twice (`taken`; `current` is this line's own choice).
 */
export function itemOptions(
  items: readonly ItemLike[],
  {
    availableByItem,
    taken,
    current,
  }: {
    availableByItem?: Readonly<Record<number, number>>;
    taken?: ReadonlySet<string>;
    current?: string;
  } = {},
): PickerOption[] {
  return items
    .map((item): PickerOption => {
      const free = availableByItem?.[item.id] ?? item.available;
      const value = String(item.id);
      const duplicate = Boolean(taken?.has(value)) && value !== current;
      return {
        value,
        label: item.name,
        detail: `Owned by ${item.owner_name}`,
        tag: `${free} available`,
        tagTone: free > 0 ? "neutral" : "red",
        group: String(item.location),
        keywords: `${item.owner_name} ${item.location_name}`,
        image: item.cover ?? null,
        disabled: duplicate,
        disabledNote: duplicate ? "Already on this loan" : undefined,
      };
    })
    .sort(byName);
}

/** One group per room that has an item, in alphabetical order. */
export function locationGroups(rows: readonly { location: number; location_name: string }[]): PickerGroup[] {
  const seen = new Map<number, string>();
  for (const row of rows) seen.set(row.location, row.location_name);
  return [...seen].map(([location, label]) => ({ value: String(location), label })).sort(byName);
}

/** What a committee has in the store room, as options to take out (found by room and name). */
export function storedItemOptions(
  items: readonly { name: string; location: number; location_name: string; stored_qty: number }[],
): PickerOption[] {
  return items
    .map((item): PickerOption => ({
      value: storedItemKey(item),
      label: item.name,
      tag: `${item.stored_qty} stored`,
      group: String(item.location),
      keywords: item.location_name,
    }))
    .sort(byName);
}

/** The key of something in storage: the ledger identifies it by its room and its (lower-cased) name. */
export const storedItemKey = (item: { location: number; name: string }) => `${item.location}|${item.name}`;
