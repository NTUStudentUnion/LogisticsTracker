import { Outlet } from "react-router-dom";
import { AuthProvider } from "@/auth/AuthContext";
import { ToastProvider } from "@/components/ui";
import { ThemeProvider } from "@/theme";

/**
 * Providers that need the router (auth redirects on 401) live under the root route. The theme is the
 * outermost, so the loading screen, the sign-in page and the error screens are themed as well.
 */
export function Providers() {
  return (
    <ThemeProvider>
      <ToastProvider>
        <AuthProvider>
          <Outlet />
        </AuthProvider>
      </ToastProvider>
    </ThemeProvider>
  );
}
