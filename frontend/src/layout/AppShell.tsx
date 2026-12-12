import * as Dialog from "@radix-ui/react-dialog";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import {
  Archive,
  ArrowLeftRight,
  Bell,
  ChevronDown,
  LayoutDashboard,
  List,
  LogOut,
  Mail,
  Menu,
  Package,
  ScrollText,
  Settings,
  ShieldCheck,
  UserRound,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Logo } from "@/components/Logo";
import { cn } from "@/components/ui";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Shown when the user holds any of these permissions (always shown when omitted). */
  anyOf?: string[];
  end?: boolean;
}

const MAIN_NAV: NavItem[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/inventory", label: "Inventory", icon: Package, anyOf: ["inventory.view"] },
  {
    to: "/loans",
    label: "Loans",
    icon: ArrowLeftRight,
    anyOf: ["loans.view", "loans.view_all", "loans.manage"],
  },
  {
    to: "/storage",
    label: "Storage",
    icon: Archive,
    anyOf: ["storage.view", "storage.view_all", "storage.manage"],
  },
];

const ADMIN_NAV: NavItem[] = [
  { to: "/admin/users", label: "Users", icon: Users, anyOf: ["users.manage"] },
  { to: "/admin/roles", label: "Roles", icon: ShieldCheck, anyOf: ["roles.manage"] },
  { to: "/admin/lists", label: "Lists", icon: List, anyOf: ["catalog.manage"] },
  { to: "/admin/audit", label: "Audit log", icon: ScrollText, anyOf: ["audit.view"] },
  { to: "/admin/emails", label: "Email outbox", icon: Mail, anyOf: ["settings.manage"] },
  { to: "/admin/settings", label: "Settings", icon: Settings, anyOf: ["settings.manage"] },
];

function NavSection({
  title,
  items,
  onNavigate,
}: {
  title?: string;
  items: NavItem[];
  onNavigate: () => void;
}) {
  const { canAny } = useAuth();
  const visible = items.filter((item) => !item.anyOf || canAny(...item.anyOf));
  if (visible.length === 0) return null;
  return (
    <div>
      {title && (
        <p className="px-3 pt-5 pb-1 text-[11px] font-semibold tracking-widest text-sidebar-ink-muted uppercase">
          {title}
        </p>
      )}
      <ul className="space-y-0.5">
        {visible.map(({ to, label, icon: Icon, end }) => (
          <li key={to}>
            <NavLink
              to={to}
              end={end}
              onClick={onNavigate}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-3 rounded-lg border-l-4 px-3 py-2 font-medium transition-colors",
                  "focus-visible:outline-sidebar-ink",
                  isActive
                    ? "border-sidebar-marker bg-sidebar-active text-sidebar-ink"
                    : "border-transparent text-sidebar-ink-muted hover:bg-sidebar-hover hover:text-sidebar-ink",
                )
              }
            >
              <Icon className="size-[18px]" aria-hidden />
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
    </div>
  );
}

function UserMenu() {
  const { user, signOut } = useAuth();
  if (!user) return null;
  // The tint alone (surface-hover on surface-raised) is about 1.2:1, so it cannot be the only sign of
  // keyboard focus. Keep the global focus ring and draw it inside the item, within the menu's padding.
  const item =
    "flex cursor-pointer items-center gap-2 rounded-md px-3 py-2 text-ink focus-visible:-outline-offset-2 data-[highlighted]:bg-surface-hover";
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sidebar-ink hover:bg-sidebar-active focus-visible:outline-sidebar-ink">
        <span
          aria-hidden
          className="grid size-9 shrink-0 place-items-center rounded-full bg-sidebar-active font-semibold"
        >
          {user.display_name.slice(0, 1).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{user.display_name}</span>
          <span className="block truncate text-xs text-sidebar-ink-muted">{user.role.name}</span>
        </span>
        <ChevronDown className="size-4 shrink-0" aria-hidden />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          side="top"
          align="start"
          sideOffset={6}
          className="z-50 min-w-56 rounded-card border border-line bg-surface-raised p-1 text-ink shadow-xl"
        >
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

/** Tailwind's `lg`: from here the sidebar is permanent and the drawer is not used. */
const DESKTOP = "(min-width: 64rem)";

export function AppShell() {
  const [open, setOpen] = useState(false);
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

  const sidebar = (
    <div className="flex h-full flex-col bg-sidebar text-sidebar-ink">
      <div className="px-5 pt-6 pb-4">
        <Link to="/" onClick={close} aria-label="NTUSU Store Room Logistics, home">
          {/* The logo is used as supplied: the white lockup on the sidebar's blue, never recoloured. */}
          <Logo on="sidebar" alt="NTUSU" className="h-11 w-auto" />
        </Link>
        <p className="mt-3 text-[11px] font-semibold tracking-widest text-sidebar-ink-muted uppercase">
          Store Room Logistics
        </p>
      </div>
      <nav aria-label="Main" className="flex-1 overflow-y-auto px-3 pb-4">
        <NavSection items={MAIN_NAV} onNavigate={close} />
        <NavSection title="Administration" items={ADMIN_NAV} onNavigate={close} />
      </nav>
      <div className="border-t border-sidebar-line p-3">
        <UserMenu />
      </div>
    </div>
  );

  return (
    <div className="min-h-screen lg:pl-64">
      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 hidden w-64 lg:block">{sidebar}</aside>

      {/* Mobile top bar and drawer. The drawer is a Radix dialog, so it traps and restores focus,
          closes on Escape or a tap on the backdrop, and has no focusable backdrop button. */}
      <Dialog.Root open={open} onOpenChange={setOpen}>
        <div className="sticky top-0 z-30 flex items-center justify-between bg-sidebar px-4 py-3 lg:hidden">
          <Dialog.Trigger
            aria-label="Open menu"
            className="rounded-lg p-1 text-sidebar-ink hover:bg-sidebar-active focus-visible:outline-sidebar-ink"
          >
            <Menu className="size-6" aria-hidden />
          </Dialog.Trigger>
          <Logo on="sidebar" alt="NTUSU" className="h-8 w-auto" />
          <span className="size-8" aria-hidden />
        </div>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-scrim lg:hidden" />
          <Dialog.Content
            aria-describedby={undefined}
            className="fixed inset-y-0 left-0 z-50 w-72 max-w-[85vw] lg:hidden"
          >
            <Dialog.Title className="sr-only">Menu</Dialog.Title>
            {/* First in the tab order, so it is where focus lands when the drawer opens. */}
            <Dialog.Close
              aria-label="Close menu"
              className="absolute top-4 right-3 rounded-lg p-1 text-sidebar-ink hover:bg-sidebar-active focus-visible:outline-sidebar-ink"
            >
              <X className="size-5" aria-hidden />
            </Dialog.Close>
            {sidebar}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      <main key={location.pathname} className="mx-auto max-w-6xl p-4 sm:p-6 lg:p-8">
        <Outlet />
      </main>
    </div>
  );
}
