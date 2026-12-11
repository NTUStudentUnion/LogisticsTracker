// NTUSU house style: dates like "3 Nov 2020", times like "08:30am", British English.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Parse "2020-11-03" as a local calendar date (not UTC midnight, which can land on the day before). */
function parseDateOnly(value: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return null;
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

function toDate(value: string | Date): Date | null {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  const dateOnly = parseDateOnly(value);
  if (dateOnly) return dateOnly;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/** "3 Nov 2020". Returns an en dash for empty values so table cells never look broken. */
export function formatDate(value: string | Date | null | undefined): string {
  if (!value) return "–";
  const date = toDate(value);
  if (!date) return "–";
  return `${date.getDate()} ${MONTHS[date.getMonth()]} ${date.getFullYear()}`;
}

/** "08:30am" (lower-case am/pm, 12-hour clock with leading zero). */
export function formatTime(value: string | Date): string {
  const date = toDate(value);
  if (!date) return "";
  const hours = date.getHours();
  const suffix = hours >= 12 ? "pm" : "am";
  const twelve = hours % 12 === 0 ? 12 : hours % 12;
  return `${String(twelve).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}${suffix}`;
}

/** "3 Nov 2020, 08:30am". */
export function formatDateTime(value: string | Date | null | undefined): string {
  if (!value) return "–";
  const date = toDate(value);
  if (!date) return "–";
  return `${formatDate(date)}, ${formatTime(date)}`;
}

/** Local calendar date as "YYYY-MM-DD", the format date inputs and the API use. */
export function toISODate(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

export function todayISO(): string {
  return toISODate(new Date());
}

export function addDays(iso: string, days: number): string {
  const date = parseDateOnly(iso) ?? new Date();
  date.setDate(date.getDate() + days);
  return toISODate(date);
}

/** "1 item", "3 items". */
export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** "overdue by 3 days", "due today", "due in 2 days", "due tomorrow". */
export function dueLabel(dueDate: string, today = todayISO()): string {
  const due = parseDateOnly(dueDate);
  const now = parseDateOnly(today);
  if (!due || !now) return "";
  const days = Math.round((due.getTime() - now.getTime()) / 86_400_000);
  if (days < 0) return `overdue by ${plural(-days, "day")}`;
  if (days === 0) return "due today";
  if (days === 1) return "due tomorrow";
  return `due in ${days} days`;
}
