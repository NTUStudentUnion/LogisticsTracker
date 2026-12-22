/**
 * What the dashboard says in words and in its "Needs attention" list, worked out from the summary the server
 * sends (`GET /api/v1/dashboard/`). Pure, so it is tested in Node.
 */
import type { Dashboard } from "@/api/types";
import { plural } from "./format";
import { buildNotifications, type AppNotification } from "./notifications";

/**
 * One short sentence on the two things that cannot wait, overdue loans and decisions; the list under it has
 * the rest. "" for a person whose role shows them neither loans nor storage.
 */
export function dashboardSummary({ loans, storage }: Dashboard): string {
  if (!loans && !storage) return "";
  const parts: string[] = [];
  const say = (count: number, noun: string, one: string, many: string) => {
    if (count > 0) parts.push(`${plural(count, noun)} ${count === 1 ? one : many}`);
  };
  say(loans?.overdue ?? 0, "loan", "is overdue", "are overdue");
  say(
    (loans?.waiting ?? 0) + (storage?.waiting ?? 0),
    "request",
    "is waiting for a decision",
    "are waiting for a decision",
  );
  return parts.length > 0 ? `${parts.join(" and ")}.` : "Nothing is overdue or waiting for a decision.";
}

/** The bell's list without low stock, which the dashboard shows in a panel of its own. */
export function attentionList(dashboard: Dashboard): AppNotification[] {
  return buildNotifications({ ...dashboard, inventory: null });
}

/** The lists the server cuts short, where there is more than it sent: what to link to for the rest. */
export function moreToSee({ loans, storage }: Dashboard): { to: string; label: string }[] {
  const more: { to: string; label: string }[] = [];
  if (loans && loans.overdue > loans.overdue_list.length) {
    more.push({ to: "/loans?view=overdue", label: `All ${loans.overdue} overdue loans` });
  }
  if (loans && loans.waiting > loans.waiting_list.length) {
    more.push({ to: "/loans?view=requested", label: `All ${loans.waiting} loan requests` });
  }
  if (storage && storage.waiting > storage.waiting_list.length) {
    more.push({
      to: "/storage?tab=requests&view=requested",
      label: `All ${storage.waiting} storage requests`,
    });
  }
  return more;
}
