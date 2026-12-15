// What the account avatar shows. NTU accounts come from Microsoft with their display name (and email) wrapped
// in "#", so the first character is always "#". Committee accounts look like
// "#Students' Union-Information Technology Committee Chairperson#" and show the committee's code (ITC);
// everyone else shows the first letter of their name, without the "#".

/** A committee as the API gives it: the short name (the code, "ITC") and, when set, the full name. */
export interface AvatarCommittee {
  name: string;
  full_name?: string | null;
}

export type AvatarLabel =
  | { kind: "committee"; label: string; committee: string }
  | { kind: "person"; label: string };

// Words that do not count when two committee names are compared or an acronym is made:
// "Information and Technology Committee" and "Information Technology Committee" are the same committee.
const MINOR_WORDS = new Set(["and", "of", "the", "for", "&"]);

// Leading and trailing "#", spaces, punctuation and symbols.
const EDGES = /^[\s#\p{P}\p{S}]+|[\s#\p{P}\p{S}]+$/gu;

// The union's prefix on its accounts: "Students' Union-", "NTU Students' Union - ".
const UNION_PREFIX = /^(?:NTU\s+)?Students['’]?\s+Union\s*[-–—:]\s*/iu;

// The committee part of the name: everything up to the first "Committee" or "Office".
const COMMITTEE_PART = /^(.*?\b(?:Committee|Office))(?![\p{L}\p{N}])/iu;

/** The name without the "#" (or other punctuation) that wraps it. */
export function cleanName(name: string | null | undefined): string {
  return (name ?? "").normalize("NFC").replace(EDGES, "");
}

function words(text: string): string[] {
  return text
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .split(/[^\p{L}\p{N}&]+/u)
    .filter((word) => word && !MINOR_WORDS.has(word));
}

/**
 * The committee named by a committee account ("Information Technology Committee" in
 * "#Students' Union-Information Technology Committee Chairperson#"), or `null` for anyone else.
 */
export function committeePart(displayName: string | null | undefined): string | null {
  const body = cleanName(displayName).replace(UNION_PREFIX, "");
  const match = COMMITTEE_PART.exec(body);
  if (!match) return null;
  const part = match[1].trim();
  // "Committee" or "Office" alone names no committee.
  return words(part).length >= 2 ? part : null;
}

/** "ITC" from "Information Technology Committee": the first letter of each word that counts. */
export function committeeAcronym(part: string): string {
  return words(part)
    .map((word) => Array.from(word)[0])
    .join("")
    .toUpperCase();
}

/** The code of the committee in `part`, from the committee list when it is there, else its acronym. */
export function committeeCode(part: string, committees: readonly AvatarCommittee[] = []): string {
  const wanted = words(part).join(" ");
  const known = committees.find(
    (committee) => committee.full_name && words(committee.full_name).join(" ") === wanted,
  );
  return known ? known.name.trim() : committeeAcronym(part);
}

function firstLetter(text: string): string | null {
  const match = /[\p{L}\p{N}]/u.exec(cleanName(text));
  return match ? match[0].toLocaleUpperCase() : null;
}

/**
 * What the avatar of an account shows: a committee account's code ("ITC"), or the first letter of a
 * person's name (then of their email) without the "#" that NTU accounts carry. "?" when there is neither.
 */
export function avatarLabel(
  displayName: string | null | undefined,
  options: { email?: string | null; committees?: readonly AvatarCommittee[] } = {},
): AvatarLabel {
  const part = committeePart(displayName);
  if (part) {
    const label = committeeCode(part, options.committees);
    if (label) return { kind: "committee", label, committee: part };
  }
  const local = (options.email ?? "").split("@")[0];
  return { kind: "person", label: firstLetter(displayName ?? "") ?? firstLetter(local) ?? "?" };
}
