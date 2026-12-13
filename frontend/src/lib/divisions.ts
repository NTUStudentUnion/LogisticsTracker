import { groupsFor, type PickerGroup, type PickerOption, type PickerTone } from "./picker";

/**
 * The five divisions the union groups its committees under (ntususg.org/excos), in the order the union
 * shows them. Keep this equal to `Division` in `backend/apps/catalog/models.py` (a test reads that file).
 *
 * A division's colour is only there to tell the groups apart at a glance, and every place it is used also
 * writes the division's name. Each is a status tone, so it follows the theme and keeps its contrast.
 */
export const DIVISIONS = [
  { value: "policy", label: "Policy", tone: "blue" },
  { value: "finance", label: "Finance", tone: "teal" },
  { value: "student_activities", label: "Student Activities", tone: "coral" },
  { value: "communications", label: "Communications", tone: "sky" },
  { value: "secretariat", label: "Secretariat", tone: "yellow" },
] as const satisfies readonly PickerGroup[];

/** A committee in no division: the union as a whole. */
export const NO_DIVISION: PickerGroup = { value: "", label: "Whole union", tone: "neutral" };

export const DIVISION_GROUPS: readonly PickerGroup[] = [...DIVISIONS, NO_DIVISION];

export function divisionLabel(value: string | null | undefined): string {
  return DIVISION_GROUPS.find((group) => group.value === (value ?? ""))?.label ?? "";
}

const divisionTone = (value: string | null | undefined): PickerTone =>
  DIVISION_GROUPS.find((group) => group.value === (value ?? ""))?.tone ?? "neutral";

/** What a picker needs to know about a committee: the list's rows and a person's own committees both fit. */
export interface CommitteeLike {
  id: number;
  name: string;
  full_name?: string;
  division?: string;
}

/** The committee's full name; the short name when none was set. */
export const committeeLabel = (committee: Pick<CommitteeLike, "name" | "full_name">) =>
  committee.full_name?.trim() || committee.name;

/** `pinned`: the signed-in person belongs to it, so a picker lists it ahead of the others. */
export function committeeOption(committee: CommitteeLike, pinned = false): PickerOption {
  const label = committeeLabel(committee);
  return {
    value: String(committee.id),
    label,
    ...(pinned ? { pinned } : {}),
    // The abbreviation is a tag beside the full name, and is searched first ("osc" finds OSC). A
    // committee with no full name already shows its short name as the label, so it has no tag.
    short: label === committee.name ? undefined : committee.name,
    group: committee.division ?? "",
    tagTone: divisionTone(committee.division),
    // Typing "finance" finds the finance committees, and the short name is always findable.
    keywords: `${committee.name} ${divisionLabel(committee.division)}`,
  };
}

/**
 * Committees as picker options, by full name (the picker groups them by division). `mine` are the ids of the
 * committees the signed-in person belongs to: they are pinned, which a picker lists first. Leave it out where
 * the choice is not about the person themselves (an administrator choosing another person's committees).
 */
export function committeeOptions(
  committees: readonly CommitteeLike[],
  mine: Iterable<number> = [],
): PickerOption[] {
  const own = new Set(mine);
  return committees
    .map((committee) => committeeOption(committee, own.has(committee.id)))
    .sort((a, b) => a.label.localeCompare(b.label, "en", { sensitivity: "base" }));
}

/** The division headings and chips for a set of options: only those that have a committee. */
export const committeeGroups = (options: PickerOption[]) => groupsFor(options, DIVISION_GROUPS);
