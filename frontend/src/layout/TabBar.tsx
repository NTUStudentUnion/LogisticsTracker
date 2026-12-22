import * as Dialog from "@radix-ui/react-dialog";
import { Ellipsis, X } from "lucide-react";
import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { cn, overlayClass } from "@/components/ui";
import { ADMIN_NAV, MAIN_NAV, visibleNav } from "./navigation";

const tabClass =
  "flex min-h-[56px] min-w-0 flex-1 flex-col items-center justify-center gap-0.5 px-1 text-xs " +
  "focus-visible:-outline-offset-2";

/** The pill behind the icon of the section you are in: a second cue beside the colour and the weight. */
function TabIcon({ active, children }: { active: boolean; children: ReactNode }) {
  return (
    <span
      className={cn(
        "grid h-7 w-14 max-w-full place-items-center rounded-full transition-colors",
        active && "bg-tone-blue text-tone-blue-ink",
      )}
    >
      {children}
    </span>
  );
}

/**
 * The main sections along the bottom of a phone or a small tablet, where a thumb reaches. People who also
 * have administration pages get a More tab that opens them in a sheet (`MoreSheet`, in the same
 * `Dialog.Root` as this bar).
 */
export function TabBar() {
  const { canAny } = useAuth();
  const { pathname } = useLocation();
  const tabs = visibleNav(MAIN_NAV, canAny);
  const hasMore = visibleNav(ADMIN_NAV, canAny).length > 0;
  const inMore = pathname.startsWith("/admin");

  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-30 flex border-t border-line bg-surface-raised/90 backdrop-blur-lg reduced-transparency:bg-surface-raised reduced-transparency:backdrop-blur-none lg:hidden"
    >
      {tabs.map(({ to, label, icon: Icon, end }) => (
        <NavLink
          key={to}
          to={to}
          end={end}
          className={({ isActive }) => cn(tabClass, isActive ? "font-semibold text-brand" : "text-ink-muted")}
        >
          {({ isActive }) => (
            <>
              <TabIcon active={isActive}>
                <Icon className="size-5" aria-hidden />
              </TabIcon>
              <span className="max-w-full truncate">{label}</span>
            </>
          )}
        </NavLink>
      ))}
      {hasMore && (
        <Dialog.Trigger
          aria-current={inMore ? "true" : undefined}
          className={cn(tabClass, inMore ? "font-semibold text-brand" : "text-ink-muted")}
        >
          <TabIcon active={inMore}>
            <Ellipsis className="size-5" aria-hidden />
          </TabIcon>
          <span>More</span>
        </Dialog.Trigger>
      )}
    </nav>
  );
}

/** The administration pages, in a sheet from the bottom. */
export function MoreSheet({ onNavigate }: { onNavigate: () => void }) {
  const { canAny } = useAuth();
  const items = visibleNav(ADMIN_NAV, canAny);
  return (
    <Dialog.Portal>
      <Dialog.Overlay className={cn(overlayClass, "lg:hidden")} />
      <Dialog.Content
        aria-describedby={undefined}
        className="fixed inset-x-0 bottom-0 z-50 max-h-[85dvh] overflow-y-auto rounded-t-2xl border border-line bg-surface-raised p-3 text-ink shadow-xl data-[state=closed]:animate-sheet-out data-[state=open]:animate-sheet-in lg:hidden"
      >
        <div className="flex items-center justify-between gap-3 px-2 pb-1">
          <Dialog.Title className="section-title">Administration</Dialog.Title>
          <Dialog.Close
            aria-label="Close"
            className="rounded-lg p-2.5 text-ink-muted hover:bg-surface-hover hover:text-brand"
          >
            <X className="size-5" aria-hidden />
          </Dialog.Close>
        </div>
        <ul>
          {items.map(({ to, label, icon: Icon }) => (
            <li key={to}>
              <NavLink
                to={to}
                onClick={onNavigate}
                className={({ isActive }) =>
                  cn(
                    "flex min-h-[48px] items-center gap-3 rounded-lg px-3 focus-visible:-outline-offset-2",
                    isActive ? "bg-surface-hover font-semibold text-brand" : "hover:bg-surface-hover",
                  )
                }
              >
                <Icon className="size-5 shrink-0 text-ink-muted" aria-hidden />
                {label}
              </NavLink>
            </li>
          ))}
        </ul>
      </Dialog.Content>
    </Dialog.Portal>
  );
}
