/** Query-string changes: a non-empty string sets the key, anything else removes it. */
export type SearchParamUpdates = Record<string, string | null | undefined>;

/** A copy of `current` with `updates` applied, leaving other keys untouched. */
export function withSearchParams(current: URLSearchParams, updates: SearchParamUpdates): URLSearchParams {
  const next = new URLSearchParams(current);
  for (const [key, value] of Object.entries(updates)) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return next;
}

/** `path` with the query string of `params`, or the bare path when there is none. */
export function withSearch(path: string, params: URLSearchParams): string {
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}
