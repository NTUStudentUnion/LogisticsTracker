import { Link, Navigate, Outlet, createBrowserRouter, useLocation } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { AppShell } from "@/layout/AppShell";
import { Card, EmptyState, LinkButton } from "@/components/ui";
import { needsProfileSetup } from "@/lib/profile";
import { DashboardPage } from "@/pages/DashboardPage";
import { LoginPage } from "@/pages/LoginPage";
import { WelcomePage } from "@/pages/WelcomePage";
import { Providers } from "@/Providers";

/** A route whose page is fetched on first visit, so the first load only carries the shell. */
const page = (load: () => Promise<Record<string, unknown>>, name: string) => async () => ({
  Component: (await load())[name] as React.ComponentType,
});

/** Signed-out visitors go to sign-in, and come back to the page they asked for afterwards. */
function RequireAuth() {
  const { user } = useAuth();
  const location = useLocation();
  if (!user) {
    const next = location.pathname + location.search;
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
  }
  // A first visit (or a name that is only a guess): the welcome page comes first, and the page they asked for
  // follows at the same address once it is saved.
  if (needsProfileSetup(user)) return <WelcomePage user={user} />;
  return <Outlet />;
}

/** Hides a page from users whose role lacks every one of `anyOf`. */
export function RequirePermission({ anyOf }: { anyOf: string[] }) {
  const { canAny } = useAuth();
  if (!canAny(...anyOf)) {
    return (
      <Card>
        <EmptyState
          title="You do not have access to this page"
          action={<LinkButton to="/">Back to the dashboard</LinkButton>}
        >
          Your role does not include this. Ask the Operations Support Committee if you think it should.
        </EmptyState>
      </Card>
    );
  }
  return <Outlet />;
}

/** Shown instead of a blank page or a stack trace when something unexpected breaks while rendering. */
function ErrorScreen() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-canvas p-6">
      <Card className="max-w-md text-center">
        <EmptyState
          title="Something went wrong"
          action={
            <a href="/" className="font-medium text-brand hover:underline">
              Reload the app
            </a>
          }
        >
          An unexpected error stopped this page from loading. Reloading usually fixes it. If it keeps
          happening, tell the Operations Support Committee what you were doing.
        </EmptyState>
      </Card>
    </div>
  );
}

function NotFound() {
  return (
    <Card>
      <EmptyState
        title="Page not found"
        action={
          <Link to="/" className="font-medium text-brand hover:underline">
            Go to the dashboard
          </Link>
        }
      >
        The page you were looking for does not exist, or has moved.
      </EmptyState>
    </Card>
  );
}

export const router = createBrowserRouter([
  {
    element: <Providers />,
    errorElement: <ErrorScreen />,
    children: [
      { path: "/login", element: <LoginPage /> },
      {
        element: <RequireAuth />,
        children: [
          // An assistant sends the person here to say what it may do. It has no sidebar: it is one decision.
          {
            path: "oauth/authorize",
            lazy: page(() => import("@/pages/oauth/ConsentPage"), "ConsentPage"),
          },
          {
            element: <AppShell />,
            children: [
              { index: true, element: <DashboardPage /> },
              {
                element: <RequirePermission anyOf={["inventory.view", "inventory.manage"]} />,
                children: [
                  {
                    path: "inventory",
                    lazy: page(() => import("@/pages/inventory/InventoryPage"), "InventoryPage"),
                  },
                  {
                    path: "inventory/:id",
                    lazy: page(() => import("@/pages/inventory/ItemPage"), "ItemPage"),
                  },
                ],
              },
              {
                element: <RequirePermission anyOf={["loans.view", "loans.view_all", "loans.manage"]} />,
                children: [
                  { path: "loans", lazy: page(() => import("@/pages/loans/LoansPage"), "LoansPage") },
                  {
                    path: "loans/:id",
                    lazy: page(() => import("@/pages/loans/LoanDetailPage"), "LoanDetailPage"),
                  },
                ],
              },
              {
                element: <RequirePermission anyOf={["loans.request", "loans.manage"]} />,
                children: [
                  {
                    path: "loans/new",
                    lazy: page(() => import("@/pages/loans/LoanFormPage"), "LoanFormPage"),
                  },
                ],
              },
              {
                element: <RequirePermission anyOf={["storage.view", "storage.view_all", "storage.manage"]} />,
                children: [
                  { path: "storage", lazy: page(() => import("@/pages/storage/StoragePage"), "StoragePage") },
                  {
                    path: "storage/requests/:id",
                    lazy: page(() => import("@/pages/storage/StorageDetailPage"), "StorageDetailPage"),
                  },
                ],
              },
              {
                element: <RequirePermission anyOf={["storage.request", "storage.manage"]} />,
                children: [
                  {
                    path: "storage/new",
                    lazy: page(() => import("@/pages/storage/StorageFormPage"), "StorageFormPage"),
                  },
                ],
              },
              {
                path: "admin",
                children: [
                  {
                    element: <RequirePermission anyOf={["users.manage"]} />,
                    children: [
                      { path: "users", lazy: page(() => import("@/pages/admin/UsersPage"), "UsersPage") },
                    ],
                  },
                  {
                    element: <RequirePermission anyOf={["roles.manage"]} />,
                    children: [
                      { path: "roles", lazy: page(() => import("@/pages/admin/RolesPage"), "RolesPage") },
                    ],
                  },
                  {
                    element: <RequirePermission anyOf={["catalog.manage"]} />,
                    children: [
                      { path: "lists", lazy: page(() => import("@/pages/admin/ListsPage"), "ListsPage") },
                    ],
                  },
                  {
                    element: <RequirePermission anyOf={["audit.view"]} />,
                    children: [
                      { path: "audit", lazy: page(() => import("@/pages/admin/AuditPage"), "AuditPage") },
                    ],
                  },
                  {
                    element: <RequirePermission anyOf={["settings.manage"]} />,
                    children: [
                      { path: "emails", lazy: page(() => import("@/pages/admin/EmailsPage"), "EmailsPage") },
                      {
                        path: "settings",
                        lazy: page(() => import("@/pages/admin/SettingsPage"), "SettingsPage"),
                      },
                    ],
                  },
                ],
              },
              {
                path: "settings/notifications",
                lazy: page(() => import("@/pages/settings/NotificationsPage"), "NotificationsPage"),
              },
              {
                path: "settings/profile",
                lazy: page(() => import("@/pages/settings/ProfilePage"), "ProfilePage"),
              },
              {
                path: "settings/assistant-tutorial",
                lazy: page(() => import("@/pages/settings/AssistantTutorialPage"), "AssistantTutorialPage"),
              },
              { path: "*", element: <NotFound /> },
            ],
          },
        ],
      },
    ],
  },
]);
