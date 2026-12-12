import { useIsMutating, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ApiError, UNAUTHORISED_EVENT, api, call } from "@/api/client";
import type { Me } from "@/api/types";
import { Spinner } from "@/components/ui";
import { THEME_MUTATION_KEY, useTheme } from "@/theme";

interface AuthValue {
  user: Me | null;
  /** True if the signed-in user holds this permission code. */
  can: (code: string) => boolean;
  /** True if they hold at least one of these. */
  canAny: (...codes: string[]) => boolean;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export const ME_KEY = ["me"] as const;

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();

  const me = useQuery({
    queryKey: ME_KEY,
    queryFn: async () => {
      try {
        return await call(api.GET("/api/auth/me"));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 5 * 60 * 1000,
    retry: false,
  });

  // Any 401 from the API means the session ended: forget the user and go to sign-in, remembering
  // where they were so they land back there afterwards.
  useEffect(() => {
    const onUnauthorised = () => {
      if (queryClient.getQueryData(ME_KEY) === null) return;
      queryClient.setQueryData(ME_KEY, null);
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== ME_KEY[0] });
      const next = location.pathname + location.search;
      navigate(`/login?next=${encodeURIComponent(next)}`, { replace: true });
    };
    window.addEventListener(UNAUTHORISED_EVENT, onUnauthorised);
    return () => window.removeEventListener(UNAUTHORISED_EVENT, onUnauthorised);
  }, [queryClient, navigate, location.pathname, location.search]);

  const user = me.data ?? null;
  const permissions = useMemo(() => new Set(user?.permissions ?? []), [user]);

  // The theme saved on the account wins over whatever this browser had mirrored in localStorage, so a
  // choice made on another device shows up here. Not while a change of theme is still being saved:
  // the account would still hold the old value and the page would flick back.
  const { setPreference } = useTheme();
  const savingTheme = useIsMutating({ mutationKey: THEME_MUTATION_KEY }) > 0;
  const savedTheme = user?.theme;
  useEffect(() => {
    if (savedTheme && !savingTheme) setPreference(savedTheme);
  }, [savedTheme, savingTheme, setPreference]);

  const signOut = useCallback(async () => {
    try {
      await call(api.POST("/api/auth/logout"));
    } finally {
      queryClient.setQueryData(ME_KEY, null);
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== ME_KEY[0] });
      navigate("/login", { replace: true });
    }
  }, [queryClient, navigate]);

  const value = useMemo<AuthValue>(
    () => ({
      user,
      can: (code) => permissions.has(code),
      canAny: (...codes) => codes.some((code) => permissions.has(code)),
      signOut,
    }),
    [user, permissions, signOut],
  );

  if (me.isPending) return <Spinner label="Loading" />;
  if (me.isError) {
    return (
      <div className="mx-auto mt-24 max-w-md rounded-card border border-line bg-surface p-6 text-center shadow-card">
        <h1 className="section-title">Cannot reach the server</h1>
        <p className="mt-2 text-ink-muted">Please check your connection and reload the page.</p>
      </div>
    );
  }
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
