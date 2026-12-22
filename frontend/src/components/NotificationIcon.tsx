import { CircleAlert, Clock, TriangleAlert, type LucideIcon } from "lucide-react";
import type { NotificationTone } from "@/lib/notifications";
import { cn } from "./ui";

const TONE: Record<NotificationTone, { icon: LucideIcon; className: string }> = {
  alert: { icon: CircleAlert, className: "bg-tone-coral text-tone-coral-ink" },
  warning: { icon: TriangleAlert, className: "bg-tone-yellow text-tone-yellow-ink" },
  info: { icon: Clock, className: "bg-tone-blue text-tone-blue-ink" },
};

/** How urgent a notification is, as a shape and a colour: the words beside it say what it is. */
export function NotificationIcon({ tone }: { tone: NotificationTone }) {
  const { icon: Icon, className } = TONE[tone];
  return (
    <span className={cn("grid size-8 shrink-0 place-items-center rounded-full", className)}>
      <Icon className="size-4" aria-hidden />
    </span>
  );
}
