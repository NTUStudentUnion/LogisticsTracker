import * as Popover from "@radix-ui/react-popover";
import { useQuery } from "@tanstack/react-query";
import { Bell, CircleAlert, Clock, Settings, TriangleAlert, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, call } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import { cn, menuMotionClass } from "@/components/ui";
import {
  badgeText,
  bellLabel,
  buildNotifications,
  readSeen,
  seenKey,
  serialiseSeen,
  unseenCount,
  type NotificationTone,
} from "@/lib/notifications";

const TONE: Record<NotificationTone, { icon: LucideIcon; className: string }> = {
  alert: { icon: CircleAlert, className: "bg-tone-coral text-tone-coral-ink" },
  warning: { icon: TriangleAlert, className: "bg-tone-yellow text-tone-yellow-ink" },
  info: { icon: Clock, className: "bg-tone-blue text-tone-blue-ink" },
};

function readStored(key: string | null): Set<string> {
  if (!key) return new Set();
  try {
    return readSeen(window.localStorage.getItem(key));
  } catch {
    return new Set(); // storage switched off: everything counts as new, which is the safe side
  }
}

/**
 * The bell in the header. It lists what needs the person's attention now, from the same dashboard summary
 * the Dashboard shows (one shared query, refreshed every minute), and marks as new whatever was not in the
 * list the last time they opened it, in this browser (see `lib/notifications.ts`). Email remains the way
 * people are told about things when they are not looking; the panel links to their email preferences.
 */
export function NotificationsMenu() {
  const { user } = useAuth();
  const dashboard = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => call(api.GET("/api/v1/dashboard/")),
    refetchInterval: 60_000,
  });
  const notifications = useMemo(() => buildNotifications(dashboard.data), [dashboard.data]);

  const key = user ? seenKey(user.id) : null;
  const [seen, setSeen] = useState(() => readStored(key));
  // What was new when the panel opened, so the dots stay while it is open even though it is now all seen.
  const [newWhenOpened, setNewWhenOpened] = useState<ReadonlySet<string>>(new Set());
  const [open, setOpen] = useState(false);

  useEffect(() => setSeen(readStored(key)), [key]);

  const count = unseenCount(notifications, seen);

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    if (!next || !key) return;
    setNewWhenOpened(new Set(notifications.filter((n) => !seen.has(n.id)).map((n) => n.id)));
    const value = serialiseSeen(notifications);
    try {
      window.localStorage.setItem(key, value);
    } catch {
      // Storage switched off: the bell simply keeps its count.
    }
    setSeen(readSeen(value));
  };

  return (
    <Popover.Root open={open} onOpenChange={onOpenChange}>
      <Popover.Trigger
        aria-label={bellLabel(count)}
        className="relative rounded-lg p-2 text-sidebar-ink hover:bg-sidebar-active focus-visible:outline-sidebar-ink"
      >
        <Bell className="size-5" aria-hidden />
        {count > 0 && (
          <span
            aria-hidden
            className="absolute -top-0.5 -right-0.5 grid h-5 min-w-5 place-items-center rounded-full bg-sidebar-marker px-1 text-xs leading-none font-bold text-sidebar"
          >
            {badgeText(count)}
          </span>
        )}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={8}
          collisionPadding={8}
          aria-label="Notifications"
          className={cn(
            "z-50 flex max-h-[min(32rem,calc(100dvh-5rem))] w-[min(24rem,calc(100vw-1rem))] flex-col",
            "origin-[var(--radix-popover-content-transform-origin)] overflow-hidden rounded-card",
            "border border-line bg-surface-raised text-ink shadow-xl",
            menuMotionClass,
          )}
        >
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <h2 className="section-title">Notifications</h2>
            <span className="text-sm text-ink-muted">
              {notifications.length === 0 ? "" : `${notifications.length} to look at`}
            </span>
          </div>

          <div className="flex-1 overflow-y-auto">
            {dashboard.isError ? (
              <p className="px-4 py-6 text-center text-danger">
                Notifications could not be loaded. Try again.
              </p>
            ) : dashboard.isPending ? (
              <p className="px-4 py-6 text-center text-ink-muted">Loading…</p>
            ) : notifications.length === 0 ? (
              <div className="px-6 py-10 text-center">
                <Bell className="mx-auto size-8 text-ink-subtle" aria-hidden />
                <p className="mt-3 font-medium">You are all caught up</p>
                <p className="mt-1 text-sm text-ink-muted">
                  Overdue loans, requests waiting for a decision and low stock show up here.
                </p>
              </div>
            ) : (
              <ul className="divide-y divide-line">
                {notifications.map((notification) => {
                  const { icon: Icon, className } = TONE[notification.tone];
                  const isNew = newWhenOpened.has(notification.id);
                  return (
                    <li key={notification.id}>
                      <Popover.Close asChild>
                        <Link
                          to={notification.to}
                          className="flex gap-3 px-4 py-3 hover:bg-surface-hover focus-visible:-outline-offset-2"
                        >
                          <span
                            className={cn("grid size-8 shrink-0 place-items-center rounded-full", className)}
                          >
                            <Icon className="size-4" aria-hidden />
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block font-medium">
                              {notification.title}
                              {isNew && <span className="sr-only"> (new)</span>}
                            </span>
                            <span className="block text-sm text-ink-muted">{notification.detail}</span>
                          </span>
                          {isNew && (
                            <span aria-hidden className="mt-2 size-2 shrink-0 rounded-full bg-danger" />
                          )}
                        </Link>
                      </Popover.Close>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="border-t border-line bg-surface-sunken px-4 py-2">
            <Popover.Close asChild>
              <Link
                to="/settings/notifications"
                className="inline-flex items-center gap-2 text-sm font-medium text-brand hover:underline"
              >
                <Settings className="size-4" aria-hidden /> Email notification settings
              </Link>
            </Popover.Close>
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
