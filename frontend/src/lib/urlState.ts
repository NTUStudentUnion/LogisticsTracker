import { useSearchParams } from "react-router-dom";

/**
 * Apply `patch` to a set of query parameters. A value equal to its default (or empty) is removed, so
 * URLs stay short and a default view has a clean URL. Changing any key other than `page` resets
 * `page`, because page 4 of an old filter usually does not exist under a new one.
 */
export function applyParams(
  current: URLSearchParams,
  patch: Record<string, string | undefined>,
  defaults: Record<string, string> = {},
): URLSearchParams {
  const next = new URLSearchParams(current);
  let filterChanged = false;
  for (const [key, value] of Object.entries(patch)) {
    const before = next.get(key) ?? defaults[key] ?? "";
    const after = value ?? "";
    if (after === "" || after === (defaults[key] ?? "")) next.delete(key);
    else next.set(key, after);
    if (key !== "page" && before !== after) filterChanged = true;
  }
  if (filterChanged && !("page" in patch)) next.delete("page");
  return next;
}

/**
 * List-page state kept in the URL (`?status=on_loan&page=2`) so it survives a refresh, works with the
 * back button and can be shared as a link. Values are strings; `defaults` lists every key the page
 * uses, with its default value. Returns `[values, set, page]`.
 */
export function useUrlState<K extends string>(defaults: Record<K, string>) {
  const [params, setParams] = useSearchParams();

  const values = {} as Record<K, string>;
  for (const key of Object.keys(defaults) as K[]) values[key] = params.get(key) ?? defaults[key];

  const set = (patch: Partial<Record<K | "page", string>>) => {
    setParams((current) => applyParams(current, patch, defaults), { replace: true });
  };

  return [values, set, Number(params.get("page") ?? "1") || 1] as const;
}
