/**
 * The notifications behind the bell in the header (`layout/NotificationsMenu.tsx`). There is no in-app
 * notification store on the server: email is the app's notification channel. The bell shows what needs
 * attention now, worked out from the dashboard summary the person can already see (`GET /api/v1/dashboard/`,
 * scoped by their role and committees): overdue loans, requests waiting for a decision, approved loans to
 * hand over, stored items past their removal date and equipment low on stock.
 *
 * "New" is remembered in this browser only: each notification has an id that changes when what it says
 * changes, and the ids seen when the panel was last opened are kept in localStorage per person. Pure, so it
 * is tested in Node.
 */
import type { Dashboard } from "@/api/types";
import { formatDate, plural } from "./format";

export type NotificationTone = "alert" | "warning" | "info";

export interface AppNotification {
  /** Stable while the thing is unchanged, so a notification seen once is not new again. */
  id: string;
  tone: NotificationTone;
  title: string;
  detail: string;
  to: string;
}

/** What needs attention, most urgent first. */
export function buildNotifications(dashboard: Dashboard | undefined): AppNotification[] {
  if (!dashboard) return [];
  const list: AppNotification[] = [];
  const { loans, storage, inventory } = dashboard;

  for (const loan of loans?.overdue_list ?? []) {
    list.push({
      id: `loan-overdue:${loan.id}`,
      tone: "alert",
      title: `${loan.reference} is ${plural(loan.days_overdue, "day")} late`,
      detail: `${loan.committee_name} · was due back ${formatDate(loan.due_date)}`,
      to: `/loans/${loan.id}`,
    });
  }
  if (storage && storage.past_removal > 0) {
    list.push({
      id: `storage-past-removal:${storage.past_removal}`,
      tone: "warning",
      title: `${plural(storage.past_removal, "stored item")} past the removal date`,
      detail: "Ask the committees to take them out",
      to: "/storage?tab=stored",
    });
  }
  for (const loan of loans?.waiting_list ?? []) {
    list.push({
      id: `loan-waiting:${loan.id}`,
      tone: "info",
      title: `Loan ${loan.reference} is waiting for a decision`,
      detail: `${loan.committee_name} · due back ${formatDate(loan.due_date)}`,
      to: `/loans/${loan.id}`,
    });
  }
  for (const entry of storage?.waiting_list ?? []) {
    list.push({
      id: `storage-waiting:${entry.id}`,
      tone: "info",
      title: `Storage request ${entry.reference} is waiting for a decision`,
      detail: `${entry.committee_name} · ${entry.direction === "put_in" ? "Put in" : "Take out"} ${entry.qty} × ${entry.name}`,
      to: `/storage/requests/${entry.id}`,
    });
  }
  if (loans && loans.to_hand_over > 0) {
    list.push({
      id: `loans-to-hand-over:${loans.to_hand_over}`,
      tone: "info",
      title: `${plural(loans.to_hand_over, "approved loan")} to hand over`,
      detail: "Approved and waiting to be collected",
      to: "/loans?view=approved",
    });
  }
  for (const item of inventory?.low_stock ?? []) {
    list.push({
      id: `low-stock:${item.id}:${item.in_room}`,
      tone: "warning",
      title: `${item.name} is low on stock`,
      detail: `${item.in_room} usable · ${item.location_name}`,
      to: `/inventory/${item.id}`,
    });
  }
  return list;
}

/** The localStorage key for one person's seen notifications. */
export const seenKey = (userId: number) => `logistics-tracker-notifications-seen:${userId}`;

/** The seen ids from storage. Anything unreadable counts as nothing seen. */
export function readSeen(raw: string | null): Set<string> {
  if (!raw) return new Set();
  try {
    const parsed: unknown = JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string") : []);
  } catch {
    return new Set();
  }
}

/**
 * What to store when the panel is opened: the ids shown now. Only the current ones are kept, so the list
 * cannot grow without end, and a problem that goes away and comes back counts as new.
 */
export function serialiseSeen(list: AppNotification[]): string {
  return JSON.stringify(list.map((notification) => notification.id));
}

export function unseenCount(list: AppNotification[], seen: ReadonlySet<string>): number {
  return list.filter((notification) => !seen.has(notification.id)).length;
}

/** The number on the bell: nothing at 0, "9+" above nine so it stays one small circle. */
export function badgeText(count: number): string {
  if (count <= 0) return "";
  return count > 9 ? "9+" : String(count);
}

/** The bell's accessible name, which carries the count a sighted person reads off the badge. */
export function bellLabel(count: number): string {
  return count > 0 ? `Notifications, ${count} new` : "Notifications";
}
