import {
  Archive,
  ArrowLeftRight,
  LayoutDashboard,
  List,
  Mail,
  Package,
  ScrollText,
  Settings,
  ShieldCheck,
  Users,
  type LucideIcon,
} from "lucide-react";
import type { SearchPage } from "@/lib/masterSearch";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Shown when the user holds any of these permissions (always shown when omitted). */
  anyOf?: string[];
  end?: boolean;
  /** Other words people may type to find the page in the master search. */
  keywords?: string;
}

export const MAIN_NAV: NavItem[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true, keywords: "home overview" },
  {
    to: "/inventory",
    label: "Inventory",
    icon: Package,
    anyOf: ["inventory.view", "inventory.manage"],
    keywords: "equipment items stock",
  },
  {
    to: "/loans",
    label: "Loans",
    icon: ArrowLeftRight,
    anyOf: ["loans.view", "loans.view_all", "loans.manage"],
    keywords: "borrow requests returns",
  },
  {
    to: "/storage",
    label: "Storage",
    icon: Archive,
    anyOf: ["storage.view", "storage.view_all", "storage.manage"],
    keywords: "store room put in take out",
  },
];

export const ADMIN_NAV: NavItem[] = [
  { to: "/admin/users", label: "Users", icon: Users, anyOf: ["users.manage"], keywords: "people invite" },
  { to: "/admin/roles", label: "Roles", icon: ShieldCheck, anyOf: ["roles.manage"], keywords: "permissions" },
  {
    to: "/admin/lists",
    label: "Lists",
    icon: List,
    anyOf: ["catalog.manage"],
    keywords: "committees locations conditions",
  },
  { to: "/admin/audit", label: "Audit log", icon: ScrollText, anyOf: ["audit.view"], keywords: "history" },
  { to: "/admin/emails", label: "Email outbox", icon: Mail, anyOf: ["settings.manage"], keywords: "mail" },
  { to: "/admin/settings", label: "Settings", icon: Settings, anyOf: ["settings.manage"], keywords: "site" },
];

/** The entries a person's permissions show. */
export function visibleNav(items: NavItem[], canAny: (...codes: string[]) => boolean): NavItem[] {
  return items.filter((item) => !item.anyOf || canAny(...item.anyOf));
}

/** Every page the master search can take a person to, with the permissions that show it. */
export const SEARCH_PAGES: SearchPage[] = [
  ...MAIN_NAV.map((item) => ({ ...item, section: "Pages" })),
  {
    to: "/loans/new",
    label: "New loan",
    anyOf: ["loans.request", "loans.manage"],
    keywords: "request borrow",
    section: "Pages",
  },
  {
    to: "/storage/new",
    label: "New storage request",
    anyOf: ["storage.request", "storage.manage"],
    keywords: "put in take out store",
    section: "Pages",
  },
  ...ADMIN_NAV.map((item) => ({ ...item, section: "Administration" })),
  {
    to: "/settings/profile",
    label: "My profile",
    keywords: "account appearance theme dark telegram bot link",
    section: "Settings",
  },
  {
    to: "/settings/notifications",
    label: "Email notifications",
    keywords: "preferences reminders telegram",
    section: "Settings",
  },
  {
    to: "/settings/assistant-tutorial",
    label: "Connect an AI assistant",
    keywords: "claude mcp tutorial access key",
    section: "Settings",
  },
];
