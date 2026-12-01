import { withStaleAuthNotification } from "../apiAuth";
import { ApiTransport, isNotFound, type ApiRequest } from "../apiTransport";
import { getApiOrigin } from "../apiUrl";

const apiTransport = new ApiTransport(`${getApiOrigin()}/api/v1`);

export const apiFetch = (endpoint: string, options?: RequestInit): Promise<Response> =>
  apiTransport.fetch(endpoint, options);

/** The raw response of a successful request; failures reject with `ApiError`. */
export const apiResponse = (endpoint: string, options?: RequestInit): Promise<Response> =>
  withStaleAuthNotification(() => apiTransport.fetchOk(endpoint, options));

export const apiRequest: ApiRequest = <T>(
  endpoint: string,
  options?: RequestInit,
) => withStaleAuthNotification(() => apiTransport.request<T>(endpoint, options));

/** Like `apiRequest`, but resolves to null when the resource does not exist. */
export async function apiRequestOrNull<T>(
  endpoint: string,
  options?: RequestInit,
): Promise<T | null> {
  try {
    return await apiRequest<T>(endpoint, options);
  } catch (error) {
    if (isNotFound(error)) return null;
    throw error;
  }
}

/** Appends the defined, non-empty `params` to `path` as a query string. */
export function withQuery(path: string, params?: object): string {
  const searchParams = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== "") searchParams.set(key, String(value));
  }
  const query = searchParams.toString();
  return query ? `${path}?${query}` : path;
}
