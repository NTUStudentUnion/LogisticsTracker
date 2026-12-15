/**
 * Adding many people at once (the Users page, "Add many people").
 *
 * An administrator pastes lines from a spreadsheet, or chooses a CSV file. This module turns that text into
 * rows, works out each row's role and committees, and says what is wrong with each row **before** anything is
 * sent. The server checks everything again and is the authority (`POST /api/v1/users/bulk/`: the rows go in
 * together or not at all), so nothing here is a security rule: it is there so that the person sees every
 * problem in the list at once instead of one at a time.
 *
 * What a line may hold, in this order when there is no header row: email, name, phone, Telegram. With a
 * header row (Email, Name, Phone, Telegram, Role, Committees, in any order, with any other columns ignored)
 * a person can also be given their own role or committees. A list of addresses, written the way a mail
 * program writes them (`Ann Lee <ann@example.com>; bob@example.com`), works too.
 */

import { DISPLAY_NAME_MAX_LENGTH } from "./displayName";
import { normaliseTelegram, phoneProblem, telegramProblem } from "./profile";

/** Keep equal to `MAX_BULK_USERS` in `backend/apps/core/limits.py`. */
export const MAX_BULK_USERS = 200;

export const EMAIL_MAX_LENGTH = 254;

/** Not the server's full rule (Django's validator is stricter about domains); it catches what a typo looks like. */
const EMAIL = /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/;
const MAILBOX = /^(.*?)\s*<([^<>\s]+@[^<>\s]+)>$/;

export type Column = "email" | "name" | "phone" | "telegram" | "role" | "committees";

/** What each column may be called in a header row, compared without capitals, spaces or punctuation. */
const ALIASES: Record<string, Column> = {
  email: "email",
  emailaddress: "email",
  mail: "email",
  name: "name",
  fullname: "name",
  displayname: "name",
  phone: "phone",
  phonenumber: "phone",
  mobile: "phone",
  mobilenumber: "phone",
  telephone: "phone",
  tel: "phone",
  telegram: "telegram",
  telegramhandle: "telegram",
  telegramusername: "telegram",
  tg: "telegram",
  role: "role",
  committee: "committees",
  committees: "committees",
};

// --- Reading the text ----------------------------------------------------------------------------------
export interface RawRecord {
  /** The line of the text this record starts on (the first is 1), so a message can say where to look. */
  line: number;
  cells: string[];
}

/** The delimiter the first line uses: a tab (what a spreadsheet copies), else a comma, else a semicolon. */
function detectDelimiter(text: string): string {
  const first = text.split(/\r\n|\n|\r/).find((line) => line.trim() !== "") ?? "";
  const count = (character: string) => first.split(character).length - 1;
  const [tabs, commas, semicolons] = [count("\t"), count(","), count(";")];
  if (tabs > 0) return "\t";
  if (commas > 0 && commas >= semicolons) return ",";
  if (semicolons > 0) return ";";
  return ",";
}

/**
 * Split text into records of cells: quoted cells may hold the delimiter, doubled quotes and line breaks,
 * blank lines are skipped, and a byte-order mark (which Excel writes) is ignored.
 */
export function parseDelimited(input: string): RawRecord[] {
  const text = input.replace(/^\uFEFF/, "");
  const delimiter = detectDelimiter(text);
  const records: RawRecord[] = [];
  let cells: string[] = [];
  let cell = "";
  let quoted = false;
  let line = 1;
  let startLine = 1;

  const endRecord = () => {
    cells.push(cell);
    if (cells.some((value) => value.trim() !== "")) records.push({ line: startLine, cells });
    cells = [];
    cell = "";
  };

  for (let index = 0; index < text.length; index++) {
    const character = text[index]!;
    if (quoted) {
      if (character === '"') {
        if (text[index + 1] === '"') {
          cell += '"';
          index++;
        } else {
          quoted = false;
        }
      } else {
        if (character === "\n") line++;
        cell += character;
      }
    } else if (character === '"' && cell.trim() === "") {
      quoted = true;
      cell = "";
    } else if (character === delimiter) {
      cells.push(cell);
      cell = "";
    } else if (character === "\n" || character === "\r") {
      if (character === "\r" && text[index + 1] === "\n") index++;
      endRecord();
      line++;
      startLine = line;
    } else {
      cell += character;
    }
  }
  endRecord();
  return records;
}

export interface ParsedRow {
  line: number;
  email: string;
  name: string;
  phone: string;
  telegram: string;
  /** The role as typed, to be matched against the roles that exist. Blank: use the default. */
  role: string;
  /** The committees as typed, separated by `;` or `|`. Blank: use the default. */
  committees: string;
}

const blankRow = (line: number): ParsedRow => ({
  line,
  email: "",
  name: "",
  phone: "",
  telegram: "",
  role: "",
  committees: "",
});

/** "Telephone number" and "telephone_number" are both `telephonenumber`. */
const normaliseHeader = (cell: string) => cell.toLowerCase().replace(/[^a-z0-9]/g, "");

const isAddress = (cell: string) => EMAIL.test(cell.trim()) || MAILBOX.test(cell.trim());

/** `Ann Lee <ann@example.com>` or `ann@example.com`, as a name and an address. */
function readAddress(cell: string): { name: string; email: string } {
  const text = cell.trim();
  const mailbox = MAILBOX.exec(text);
  if (mailbox) return { name: mailbox[1]!.replace(/^["']|["']$/g, "").trim(), email: mailbox[2]! };
  return { name: "", email: text };
}

export interface ReadText {
  rows: ParsedRow[];
  /** Set when the text cannot be read as a list at all (a header with no Email column). */
  problem: string | null;
}

/** Turn pasted text or a CSV file into rows, deciding whether its first line is a header. */
export function readRows(text: string): ReadText {
  const records = parseDelimited(text);
  if (records.length === 0) return { rows: [], problem: null };

  const first = records[0]!;
  const headings = first.cells.map((cell) => ALIASES[normaliseHeader(cell)]);
  const hasHeader = headings.some(Boolean) && !first.cells.some(isAddress);

  if (hasHeader) {
    const columns = new Map<Column, number>();
    headings.forEach((column, position) => {
      if (column && !columns.has(column)) columns.set(column, position);
    });
    if (!columns.has("email")) {
      return {
        rows: [],
        problem: "The first line looks like a header, but none of its columns is called Email.",
      };
    }
    const rows = records.slice(1).map((record) => {
      const row = blankRow(record.line);
      for (const [column, position] of columns) row[column] = (record.cells[position] ?? "").trim();
      return row;
    });
    return { rows, problem: null };
  }

  const rows: ParsedRow[] = [];
  for (const record of records) {
    // Several addresses on one line ("a@x.sg; b@y.sg", or "Ann <a@x.sg>, Bob <b@y.sg>"): one person each.
    if (record.cells.filter(isAddress).length >= 2) {
      for (const cell of record.cells.filter(isAddress)) {
        const { name, email } = readAddress(cell);
        rows.push({ ...blankRow(record.line), email, name });
      }
      continue;
    }
    const row = blankRow(record.line);
    // "Ann Lee <ann@example.com>" in the first cell already carries the name, so what follows is the phone
    // and then the Telegram username; without a name there, the second cell is the name.
    const first = readAddress(record.cells[0] ?? "");
    const columns: Column[] = first.name ? ["phone", "telegram"] : ["name", "phone", "telegram"];
    row.email = first.email;
    row.name = first.name;
    columns.forEach((column, position) => {
      row[column] = (record.cells[position + 1] ?? "").trim();
    });
    rows.push(row);
  }
  return { rows, problem: null };
}

// --- Checking the rows ---------------------------------------------------------------------------------
export interface RoleRef {
  id: number;
  name: string;
}

export interface CommitteeRef {
  id: number;
  name: string;
  full_name?: string;
  is_active?: boolean;
}

export interface Defaults {
  /** The role chosen above the list, for rows that name none. Blank: not chosen yet. */
  role: string;
  /** The committees chosen above the list, for rows that name none. */
  committees: number[];
}

export interface PreparedRow {
  line: number;
  email: string;
  display_name: string;
  phone: string;
  telegram: string;
  role: number | null;
  roleName: string;
  /** True when no role was chosen for everyone and this row names none: one message above the list, not a problem per row. */
  needsRole: boolean;
  committees: number[];
  committeeNames: string[];
  /** What is wrong with this row, in plain words. Empty when it can be sent. */
  problems: string[];
}

const lower = (text: string) => text.trim().toLowerCase();

/** Work out each row's role and committees, tidy what was typed, and say what is wrong with each row. */
export function prepareRows(
  rows: readonly ParsedRow[],
  roles: readonly RoleRef[],
  committees: readonly CommitteeRef[],
  defaults: Defaults,
): PreparedRow[] {
  const roleByName = new Map(roles.map((role) => [lower(role.name), role]));
  const defaultRole = roles.find((role) => String(role.id) === defaults.role);
  const committeeByName = new Map<string, CommitteeRef>();
  for (const committee of committees) {
    committeeByName.set(lower(committee.name), committee);
    if (committee.full_name) committeeByName.set(lower(committee.full_name), committee);
  }
  const defaultCommittees = defaults.committees
    .map((id) => committees.find((committee) => committee.id === id))
    .filter((committee): committee is CommitteeRef => !!committee);

  const firstLine = new Map<string, number>();
  return rows.map((row) => {
    const problems: string[] = [];

    const email = row.email.trim().toLowerCase();
    if (!email) problems.push("There is no email address.");
    else if (!EMAIL.test(email) || email.length > EMAIL_MAX_LENGTH) {
      problems.push(`“${row.email.trim()}” is not an email address.`);
    } else if (firstLine.has(email)) problems.push(`Already listed on row ${firstLine.get(email)}.`);
    else firstLine.set(email, row.line);

    if (row.name.length > DISPLAY_NAME_MAX_LENGTH) {
      problems.push(`The name is longer than ${DISPLAY_NAME_MAX_LENGTH} characters.`);
    }
    const phone = row.phone.trim();
    const phoneFault = phoneProblem(phone);
    if (phoneFault) problems.push(phoneFault);
    const telegram = normaliseTelegram(row.telegram);
    if (telegramProblem(telegram))
      problems.push(`“${row.telegram.trim()}” is not a Telegram username (it starts with @).`);

    let role: RoleRef | undefined;
    if (row.role.trim()) {
      role = roleByName.get(lower(row.role));
      if (!role) problems.push(`There is no role called “${row.role.trim()}”.`);
    } else {
      role = defaultRole;
    }

    let chosen: CommitteeRef[];
    if (row.committees.trim()) {
      chosen = [];
      for (const name of row.committees
        .split(/[;|]/)
        .map((part) => part.trim())
        .filter(Boolean)) {
        const committee = committeeByName.get(lower(name));
        if (!committee) problems.push(`There is no committee called “${name}”.`);
        else if (committee.is_active === false) problems.push(`“${name}” has been switched off.`);
        else if (!chosen.includes(committee)) chosen.push(committee);
      }
    } else {
      chosen = [...defaultCommittees];
    }

    return {
      line: row.line,
      email,
      display_name: row.name.trim(),
      phone,
      telegram,
      role: role?.id ?? null,
      needsRole: !role && !row.role.trim(),
      roleName: role?.name ?? "",
      committees: chosen.map((committee) => committee.id),
      committeeNames: chosen.map((committee) => committee.name),
      problems,
    };
  });
}

export interface Summary {
  ready: number;
  withProblems: number;
  /** Why nothing can be sent at all, or null. */
  blocked: string | null;
}

export function summarise(rows: readonly PreparedRow[]): Summary {
  const withProblems = rows.filter((row) => row.problems.length > 0).length;
  const blocked =
    rows.length === 0
      ? "There is nobody in the list yet."
      : rows.length > MAX_BULK_USERS
        ? `Add at most ${MAX_BULK_USERS} people at a time. This list has ${rows.length}.`
        : rows.some((row) => row.needsRole)
          ? "Choose a role for everyone above, or give each person one in the list."
          : null;
  return { ready: rows.length - withProblems, withProblems, blocked };
}

// --- Sending, and reading what came back ---------------------------------------------------------------
/** The request body for `POST /api/v1/users/bulk/`. Only call it with rows that have no problems. */
export function toRequest(rows: readonly PreparedRow[], sendInvitations: boolean) {
  return {
    users: rows.map((row) => ({
      email: row.email,
      // Left out when blank, so the server guesses a name and the person is asked for their own at first sign-in.
      ...(row.display_name ? { display_name: row.display_name } : {}),
      phone: row.phone,
      telegram: row.telegram,
      role: row.role as number,
      committees: row.committees,
    })),
    send_invitations: sendInvitations,
  };
}

const FIELD_LABELS: Record<string, string> = {
  email: "Email",
  display_name: "Name",
  phone: "Phone",
  telegram: "Telegram",
  role: "Role",
  committees: "Committees",
};

const messagesOf = (value: unknown): string =>
  Array.isArray(value)
    ? value.filter((item) => typeof item === "string").join(" ")
    : typeof value === "string"
      ? value
      : "";

/**
 * The problems the server found in each row, by the row's position in what was sent (the first is 0).
 * DRF reports only the refused rows, keyed by position; a list of every row is read the same way.
 */
export function serverRowProblems(body: unknown): Map<number, string[]> {
  const found = new Map<number, string[]>();
  const users = body && typeof body === "object" ? (body as { users?: unknown }).users : undefined;
  if (!users || typeof users !== "object") return found;
  const entries: [string, unknown][] = Array.isArray(users)
    ? users.map((value, index) => [String(index), value])
    : Object.entries(users);
  for (const [key, value] of entries) {
    const position = Number(key);
    if (!Number.isInteger(position) || !value || typeof value !== "object") continue;
    const messages = Object.entries(value as Record<string, unknown>)
      .map(([field, detail]) => [field, messagesOf(detail)] as const)
      .filter(([, text]) => text)
      .map(([field, text]) =>
        field === "non_field_errors" ? text : `${FIELD_LABELS[field] ?? field}: ${text}`,
      );
    if (messages.length > 0) found.set(position, messages);
  }
  return found;
}

/** A problem with the list as a whole (too many, none), if the server named one. */
export function serverListProblem(body: unknown): string | null {
  const users = body && typeof body === "object" ? (body as { users?: unknown }).users : undefined;
  if (!users || typeof users !== "object" || Array.isArray(users)) return null;
  return messagesOf((users as Record<string, unknown>).non_field_errors) || null;
}
