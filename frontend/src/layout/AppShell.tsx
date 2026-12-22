import * as Dialog from "@radix-ui/react-dialog";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { Bell, LogOut, Menu, PanelLeftClose, PanelLeftOpen, UserRound, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { AccountAvatar } from "@/components/AccountAvatar";
import { Logo } from "@/components/Logo";
import { cn, menuMotionClass, overlayClass } from "@/components/ui";
import { MasterSearch } from "./MasterSearch";
import { ADMIN_NAV, MAIN_NAV, type NavItem } from "./navigation";
import { NotificationsMenu } from "./NotificationsMenu";

/** Tailwind's `lg`: from here the sidebar is permanent and the drawer is not used. */
const DESKTOP = "(min-width: 64rem)";
/** Whether the desktop sidebar is folded to its icons, remembered in this browser. */
const SIDEBAR_KEY = "logistics-tracker-sidebar";
const SIDEBAR_ID = "app-sidebar";

function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem(SIDEBAR_KEY) === "collapsed";
    } catch {
      return false;
    }
  });
  const toggle = () =>
    setCollapsed((current) => {
      const next = !current;
      try {
        window.localStorage.setItem(SIDEBAR_KEY, next ? "collapsed" : "expanded");
      } catch {
        // Storage switched off: the choice lasts until the page is reloaded.
      }
      return next;
    });
  return [collapsed, toggle] as const;
}

function NavSection({
  title,
  items,
  collapsed,
  onNavigate,
}: {
  title?: string;
  items: NavItem[];
  collapsed: boolean;
  onNavigate: () => void;
}) {
  const { canAny } = useAuth();
  const visible = items.filter((item) => !item.anyOf || canAny(...item.anyOf));
  if (visible.length === 0) return null;
  return (
    <div>
      {title &&
        (collapsed ? (
          <>
            <hr aria-hidden className="mx-2 my-3 border-sidebar-line" />
            <p className="sr-only">{title}</p>
          </>
        ) : (
          <p className="px-3 pt-5 pb-1 text-xs font-semibold text-sidebar-ink-muted">{title}</p>
        ))}
      <ul className="space-y-0.5">
        {visible.map(({ to, label, icon: Icon, end }) => (
          <li key={to}>
            <NavLink
              to={to}
              end={end}
              onClick={onNavigate}
              // Folded to icons, the name is still the link's text (for screen readers) and a tooltip.
              title={collapsed ? label : undefined}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-3 rounded-lg border-l-4 py-2 font-medium transition-colors",
                  "focus-visible:outline-sidebar-ink",
                  collapsed ? "justify-center px-0" : "px-3",
                  isActive
                    ? "border-sidebar-marker bg-sidebar-active text-sidebar-ink"
                    : "border-transparent text-sidebar-ink-muted hover:bg-sidebar-hover hover:text-sidebar-ink",
                )
              }
            >
              <Icon className="size-[18px] shrink-0" aria-hidden />
              <span className={cn(collapsed && "sr-only")}>{label}</span>
            </NavLink>
          </li>
        ))}
      </ul>
    </div>
  );
}

function SidebarNav({ collapsed, onNavigate }: { collapsed: boolean; onNavigate: () => void }) {
  return (
    <nav aria-label="Main" className={cn("flex-1 overflow-y-auto pt-3 pb-4", collapsed ? "px-2" : "px-3")}>
      <NavSection items={MAIN_NAV} collapsed={collapsed} onNavigate={onNavigate} />
      <NavSection title="Administration" items={ADMIN_NAV} collapsed={collapsed} onNavigate={onNavigate} />
    </nav>
  );
}

/** The account menu at the right of the header: who is signed in, their settings and signing out. */
function UserMenu() {
  const { user, signOut } = useAuth();
  if (!user) return null;
  // The tint alone (surface-hover on surface-raised) is about 1.2:1, so it cannot be the only sign of
  // keyboard focus. Keep the global focus ring and draw it inside the item, within the menu's padding.
  const item =
    "flex cursor-pointer items-center gap-2 rounded-md px-3 py-2 text-ink focus-visible:-outline-offset-2 data-[highlighted]:bg-surface-hover";
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        aria-label={`Account: ${user.display_name}`}
        className="rounded-full p-1 text-sidebar-ink hover:bg-sidebar-active focus-visible:outline-sidebar-ink"
      >
        <AccountAvatar user={user} />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          side="bottom"
          align="end"
          sideOffset={8}
          collisionPadding={8}
          className={cn(
            "z-50 min-w-64 origin-[var(--radix-dropdown-menu-content-transform-origin)] rounded-card",
            "border border-line bg-surface-raised p-1 text-ink shadow-xl",
            menuMotionClass,
          )}
        >
          <div className="px-3 pt-2 pb-3">
            <p className="truncate font-medium">{user.display_name}</p>
            <p className="truncate text-sm text-ink-muted">{user.email}</p>
            <p className="truncate text-sm text-ink-muted">{user.role.name}</p>
          </div>
          <DropdownMenu.Separator className="my-1 h-px bg-line" />
          <DropdownMenu.Item asChild>
            <Link to="/settings/profile" className={item}>
              <UserRound className="size-4" aria-hidden /> My profile
            </Link>
          </DropdownMenu.Item>
          <DropdownMenu.Item asChild>
            <Link to="/settings/notifications" className={item}>
              <Bell className="size-4" aria-hidden /> Email notifications
            </Link>
          </DropdownMenu.Item>
          <DropdownMenu.Separator className="my-1 h-px bg-line" />
          <DropdownMenu.Item className={item} onSelect={() => void signOut()}>
            <LogOut className="size-4" aria-hidden /> Sign out
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/**
 * The signed-in layout, after Google Cloud's console: a header across the top (menu button, the lockup and
 * product name, the master search, notifications and the account menu), a sidebar under it that folds to
 * its icons on a desktop (remembered in this browser), and the page in a panel beside it. Below `lg` the
 * sidebar is a drawer opened from the same menu button.
 */
export function AppShell() {
  const [open, setOpen] = useState(false);
  const [collapsed, toggleCollapsed] = useSidebarCollapsed();
  const location = useLocation();
  const close = () => setOpen(false);

  // If the window widens past `lg` while the drawer is open (a rotated tablet, a resized window) the
  // drawer is hidden but would still be modal and keep the page unusable, so close it.
  useEffect(() => {
    const query = window.matchMedia(DESKTOP);
    const onChange = () => {
      if (query.matches) setOpen(false);
    };
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);

  const headerButton =
    "rounded-lg p-2 text-sidebar-ink hover:bg-sidebar-active focus-visible:outline-sidebar-ink";

  return (
    <div className="min-h-screen bg-canvas lg:bg-sidebar">
      {/* The mobile drawer is a Radix dialog, so it traps and restores focus, closes on Escape or a tap on
          the backdrop, and has no focusable backdrop button. Its trigger is the menu button in the header. */}
      <Dialog.Root open={open} onOpenChange={setOpen}>
        <header className="fixed inset-x-0 top-0 z-30 flex h-16 items-center gap-2 bg-sidebar px-2 text-sidebar-ink sm:gap-4 sm:px-3">
          <div className="flex shrink-0 items-center gap-1 sm:gap-2">
            <Dialog.Trigger aria-label="Open menu" className={cn(headerButton, "lg:hidden")}>
              <Menu className="size-6" aria-hidden />
            </Dialog.Trigger>
            <button
              type="button"
              onClick={toggleCollapsed}
              aria-label={collapsed ? "Expand menu" : "Collapse menu"}
              aria-expanded={!collapsed}
              aria-controls={SIDEBAR_ID}
              className={cn(headerButton, "hidden lg:block")}
            >
              <Menu className="size-6" aria-hidden />
            </button>
            <Link
              to="/"
              aria-label="NTUSU Logistics Tracker, home"
              className="flex items-center gap-3 rounded-lg px-1 py-1 focus-visible:outline-sidebar-ink"
            >
              {/* The logo is used as supplied: the white lockup on the header's blue, never recoloured. */}
              <Logo on="sidebar" alt="" className="h-7 w-auto sm:h-8" />
              <span className="hidden border-l border-sidebar-line pl-3 text-xs font-medium whitespace-nowrap text-sidebar-ink-muted sm:block">
                Logistics Tracker
              </span>
            </Link>
          </div>

          <div className="flex min-w-0 flex-1 justify-end md:justify-center md:px-4">
            <MasterSearch />
          </div>

          <div className="flex shrink-0 items-center gap-1">
            <NotificationsMenu />
            <UserMenu />
          </div>
        </header>

        <Dialog.Portal>
          <Dialog.Overlay className={cn(overlayClass, "lg:hidden")} />
          <Dialog.Content
            aria-describedby={undefined}
            className={cn(
              "fixed inset-y-0 left-0 z-50 flex w-72 max-w-[85vw] flex-col bg-sidebar text-sidebar-ink lg:hidden",
              "data-[state=closed]:animate-drawer-out data-[state=open]:animate-drawer-in",
            )}
          >
            <Dialog.Title className="sr-only">Menu</Dialog.Title>
            <div className="flex h-16 shrink-0 items-center justify-between border-b border-sidebar-line px-4">
              <Logo on="sidebar" alt="NTUSU" className="h-8 w-auto" />
              {/* The only control before the links, so it is where focus lands when the drawer opens. */}
              <Dialog.Close aria-label="Close menu" className={headerButton}>
                <X className="size-5" aria-hidden />
              </Dialog.Close>
            </div>
            <SidebarNav collapsed={false} onNavigate={close} />
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* Desktop sidebar, under the header. */}
      <aside
        id={SIDEBAR_ID}
        aria-label="Sidebar"
        className={cn(
          "fixed top-16 bottom-0 left-0 z-20 hidden flex-col bg-sidebar text-sidebar-ink motion-safe:transition-[width] lg:flex",
          collapsed ? "w-16" : "w-64",
        )}
      >
        <SidebarNav collapsed={collapsed} onNavigate={() => {}} />
        <div className={cn("border-t border-sidebar-line py-2", collapsed ? "px-2" : "px-3")}>
          <button
            type="button"
            onClick={toggleCollapsed}
            aria-expanded={!collapsed}
            aria-controls={SIDEBAR_ID}
            title={collapsed ? "Expand menu" : undefined}
            className={cn(
              "flex w-full items-center gap-3 rounded-lg py-2 text-sm font-medium text-sidebar-ink-muted hover:bg-sidebar-hover hover:text-sidebar-ink focus-visible:outline-sidebar-ink",
              collapsed ? "justify-center" : "px-3",
            )}
          >
            {collapsed ? (
              <PanelLeftOpen className="size-[18px] shrink-0" aria-hidden />
            ) : (
              <PanelLeftClose className="size-[18px] shrink-0" aria-hidden />
            )}
            <span className={cn(collapsed && "sr-only")}>{collapsed ? "Expand menu" : "Collapse menu"}</span>
          </button>
        </div>
      </aside>

      <div className={cn("pt-16 motion-safe:transition-[padding]", collapsed ? "lg:pl-16" : "lg:pl-64")}>
        {/* The page sits in a panel with a rounded corner against the header and sidebar, as in the console. */}
        <main
          key={location.pathname}
          className="min-h-[calc(100dvh-4rem)] animate-fade-in bg-canvas lg:rounded-tl-2xl lg:border-t lg:border-l lg:border-line"
        >
          <div className="mx-auto max-w-6xl p-4 sm:p-6 lg:p-8">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
