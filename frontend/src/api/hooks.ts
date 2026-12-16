import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type MutationKey,
  type QueryKey,
} from "@tanstack/react-query";
import { useToast } from "@/components/ui";
import { KEY_LIST_REFRESH_MS } from "@/lib/accessKeys";
import { api, call, errorMessage } from "./client";

/** Everything a loan change can make stale. */
export const LOAN_KEYS: QueryKey[] = [["loans"], ["loan"], ["items"], ["dashboard"]];
export const STORAGE_KEYS: QueryKey[] = [
  ["storage-entries"],
  ["storage-entry"],
  ["storage-items"],
  ["dashboard"],
];

interface MutationOptions<R, V> {
  /** Identifies the mutation, so other code can ask whether it is running (`useIsMutating`). */
  mutationKey?: MutationKey;
  /** Query keys to refetch after success. */
  invalidate?: QueryKey[];
  /** Toast shown on success. */
  success?: string;
  /** Toast the error. Turn off when the form shows `mutation.error` itself. */
  toastError?: boolean;
  onSuccess?: (result: R, variables: V) => void;
  /** Runs after a failure, whether or not the error was toasted (for example to undo an optimistic change). */
  onError?: (error: unknown, variables: V) => void;
}

/** A mutation that refreshes the listed queries and reports the outcome. */
export function useApiMutation<R, V = void>(
  action: (variables: V) => Promise<R>,
  {
    mutationKey,
    invalidate = [],
    success,
    toastError = true,
    onSuccess,
    onError,
  }: MutationOptions<R, V> = {},
) {
  const queryClient = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationKey,
    mutationFn: action,
    onSuccess: async (result, variables) => {
      await Promise.all(invalidate.map((queryKey) => queryClient.invalidateQueries({ queryKey })));
      if (success) toast.success(success);
      onSuccess?.(result, variables);
    },
    onError: (error, variables) => {
      if (toastError) toast.error(errorMessage(error));
      onError?.(error, variables);
    },
  });
}

// --- Reference data (the dropdowns) -----------------------------------------------------------------
// Small lists that rarely change, so they are cached for a while.
const REFERENCE_STALE = 5 * 60 * 1000;

/** `enabled: false` waits; the account avatar asks only for a committee account. */
export function useCommittees({ enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ["committees"],
    queryFn: () => call(api.GET("/api/v1/committees/")),
    staleTime: REFERENCE_STALE,
    enabled,
  });
}

/** Every role, for the pickers on the Users page (the list is short and administrators change it rarely). */
export function useRoles() {
  return useQuery({
    queryKey: ["roles"],
    queryFn: () => call(api.GET("/api/v1/roles/")),
    staleTime: 60_000,
  });
}

export function useLocations() {
  return useQuery({
    queryKey: ["locations"],
    queryFn: () => call(api.GET("/api/v1/locations/")),
    staleTime: REFERENCE_STALE,
  });
}

export function useConditions() {
  return useQuery({
    queryKey: ["conditions"],
    queryFn: () => call(api.GET("/api/v1/conditions/")),
    staleTime: REFERENCE_STALE,
  });
}

/** The signed-in person's AI assistant access keys. Never carries a key itself, only its first characters. */
export const ACCESS_KEYS_KEY = ["access-keys"] as const;

/**
 * The signed-in person's keys. Fetched again every minute while the page is open (TanStack Query pauses
 * that in a hidden tab, and the app-wide default fetches again when the window regains focus), because a
 * key's "last used" changes while somebody looks at the page: an assistant uses it, and the server notes
 * that at most once a minute. A list fetched once would say "Never" for ever beside a key in daily use.
 */
export function useAccessKeys() {
  return useQuery({
    queryKey: ACCESS_KEYS_KEY,
    queryFn: () => call(api.GET("/api/v1/me/tokens/")),
    refetchInterval: KEY_LIST_REFRESH_MS,
  });
}

/** The assistants the signed-in person has signed in (OAuth) that still work. Never carries a token. */
export const CONNECTIONS_KEY = ["assistant-connections"] as const;

/** Fetched again every minute, for the same reason as the keys: "last used" changes while the page is open. */
export function useConnections() {
  return useQuery({
    queryKey: CONNECTIONS_KEY,
    queryFn: () => call(api.GET("/api/v1/me/connections/")),
    refetchInterval: KEY_LIST_REFRESH_MS,
  });
}

/** Where the signed-in person's Telegram link stands: linked or not, the bot's name, the handle on the profile. */
export const TELEGRAM_KEY = ["telegram"] as const;
/** The categories the person wants on Telegram (email is chosen on its own, under `["notification-preferences"]`). */
export const TELEGRAM_PREFERENCES_KEY = ["telegram-notification-preferences"] as const;

/**
 * The person's Telegram status. Not fetched again on a timer: it changes when they link, unlink or choose, all
 * of which refetch it, and the app-wide default fetches again when the window regains focus (which is when
 * they come back from Telegram, so "the bot cannot message you yet" clears once they have pressed Start).
 */
export function useTelegramStatus() {
  return useQuery({
    queryKey: TELEGRAM_KEY,
    queryFn: () => call(api.GET("/api/v1/me/telegram/")),
  });
}

/** One item with its photos in order. `enabled` is false for an id that is not a number. */
export function useItem(id: number) {
  return useQuery({
    queryKey: ["item", id],
    queryFn: () => call(api.GET("/api/v1/items/{id}/", { params: { path: { id } } })),
    enabled: Number.isFinite(id),
  });
}

/** Every active item, for pickers. (The inventory is hundreds of rows at most.) */
export function useItemOptions(enabled = true) {
  return useQuery({
    queryKey: ["items", "options"],
    queryFn: () =>
      call(api.GET("/api/v1/items/", { params: { query: { is_active: true, page_size: 200 } } })),
    enabled,
    select: (page) => page.results,
    placeholderData: keepPreviousData,
  });
}
