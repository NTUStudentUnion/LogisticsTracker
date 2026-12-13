import { useMemo, type ComponentProps } from "react";
import { useAuth } from "@/auth/AuthContext";
import { Combobox, MultiPicker } from "@/components/Combobox";
import { DIVISION_GROUPS, committeeOptions, type CommitteeLike } from "@/lib/divisions";
import { itemOptions, locationGroups, storedItemOptions, type ItemLike } from "@/lib/itemPicker";

/**
 * The app's pickers for long lists, ready to drop in. Committees lead with their full name and are
 * grouped by division (the union's five, from ntususg.org/excos), so "Operations Support Committee" is
 * found as easily as "OSC". Equipment has no category of its own, so it is grouped by the room it is kept in.
 */
type ComboboxProps = ComponentProps<typeof Combobox>;
type Passed = Omit<ComboboxProps, "options" | "groups" | "noun" | "groupNoun" | "searchPlaceholder">;

/**
 * One committee. The ones the signed-in person belongs to are listed first (a "Your committees" section when
 * browsing, ahead of equal matches when searching): most people look for their own.
 */
export function CommitteeCombobox({
  committees,
  ...rest
}: Passed & { committees: readonly CommitteeLike[] | undefined }) {
  const { user } = useAuth();
  const mine = user?.committees;
  const options = useMemo(
    () =>
      committeeOptions(
        committees ?? [],
        (mine ?? []).map((committee) => committee.id),
      ),
    [committees, mine],
  );
  return (
    <Combobox
      {...rest}
      options={options}
      groups={DIVISION_GROUPS}
      noun="committee"
      groupNoun="division"
      searchPlaceholder="Search by name or abbreviation"
    />
  );
}

/** Several committees, for someone else (the Users page): the administrator's own are not put first. */
export function CommitteeMultiPicker({
  committees,
  ...rest
}: {
  committees: readonly CommitteeLike[] | undefined;
  values: string[];
  onChange: (values: string[]) => void;
  label: string;
  className?: string;
}) {
  const options = useMemo(() => committeeOptions(committees ?? []), [committees]);
  return (
    <MultiPicker
      {...rest}
      options={options}
      groups={DIVISION_GROUPS}
      noun="committee"
      groupNoun="division"
      searchPlaceholder="Search by name or abbreviation"
    />
  );
}

/** Equipment on a loan line. `taken` are the items other lines already use; `current` is this line's own. */
export function ItemCombobox({
  items,
  availableByItem,
  taken,
  ...rest
}: Passed & {
  items: readonly ItemLike[] | undefined;
  availableByItem?: Readonly<Record<number, number>>;
  taken?: ReadonlySet<string>;
}) {
  const options = useMemo(
    () => itemOptions(items ?? [], { availableByItem, taken, current: rest.value }),
    [items, availableByItem, taken, rest.value],
  );
  const groups = useMemo(() => locationGroups(items ?? []), [items]);
  return (
    <Combobox
      {...rest}
      options={options}
      groups={groups}
      noun="item"
      groupNoun="room"
      showImages
      searchPlaceholder="Search by name, owner or room"
    />
  );
}

/** What a committee has stored, to take out. */
export function StoredItemCombobox({
  items,
  ...rest
}: Passed & {
  items: readonly { name: string; location: number; location_name: string; stored_qty: number }[] | undefined;
}) {
  const options = useMemo(() => storedItemOptions(items ?? []), [items]);
  const groups = useMemo(() => locationGroups(items ?? []), [items]);
  return (
    <Combobox
      {...rest}
      options={options}
      groups={groups}
      noun="item"
      groupNoun="room"
      searchPlaceholder="Search by name or room"
    />
  );
}
