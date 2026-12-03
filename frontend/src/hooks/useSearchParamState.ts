import { useCallback } from "react";
import { type NavigateOptions, useSearchParams } from "react-router-dom";

import { type SearchParamUpdates, withSearchParams } from "@/lib/searchParams";

/** The URL's search params plus a setter that changes only the given keys. */
export function useSearchParamState() {
  const [searchParams, setSearchParams] = useSearchParams();
  const updateSearchParams = useCallback(
    (updates: SearchParamUpdates, options?: NavigateOptions) =>
      setSearchParams((current) => withSearchParams(current, updates), options),
    [setSearchParams],
  );
  return { searchParams, setSearchParams, updateSearchParams };
}
