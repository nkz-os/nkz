/**
 * Whether a rejected request is an answer of the access layer rather than a
 * failure. 401 belongs to the session handling and 403 means "not for this
 * role": neither is fixed by asking again, so neither gets an error-with-retry.
 * Network errors, timeouts and server errors are failures.
 */
export function isAccessAnswer(error: unknown): boolean {
  const status = (error as { response?: { status?: number } } | null)?.response?.status;
  return status === 401 || status === 403;
}

const NON_EXISTING_TENANT = 'https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant';

/**
 * True for the broker's "no such tenant" answer: a tenant it holds nothing
 * for yet. Only that typed 404; any other 404 is still a failure.
 */
export function isUnknownTenantAnswer(error: unknown): boolean {
  const response = (error as { response?: { status?: number; data?: { type?: unknown } } } | null)?.response;
  return response?.status === 404 && response.data?.type === NON_EXISTING_TENANT;
}

/** A list page: the broker holding nothing for the tenant is an empty page. */
export async function pageOrEmpty<T>(fetchPage: () => Promise<T[]>): Promise<T[]> {
  try {
    return await fetchPage();
  } catch (error) {
    if (isUnknownTenantAnswer(error)) return [];
    throw error;
  }
}

/** Why a request failed, told from its status and transport code only, never from the text it carried. */
export type FailureReason =
  | 'offline' | 'timeout' | 'not_allowed' | 'not_found' | 'conflict' | 'invalid' | 'unavailable' | 'unknown';

export function failureReason(error: unknown): FailureReason {
  const e = (error !== null && typeof error === 'object' ? error : {}) as
    { code?: unknown; request?: unknown; response?: { status?: unknown } };
  const status = typeof e.response?.status === 'number' ? e.response.status : null;
  if (status === null) {
    if (e.code === 'ECONNABORTED' || e.code === 'ETIMEDOUT') return 'timeout';
    if (e.code === 'ERR_NETWORK' || e.request !== undefined) return 'offline';
    return 'unknown';
  }
  if (status === 401 || status === 403) return 'not_allowed';
  if (status === 404) return 'not_found';
  if (status === 409) return 'conflict';
  if (status === 400 || status === 422) return 'invalid';
  if (status === 408 || status === 504) return 'timeout';
  if (status >= 500) return 'unavailable';
  return 'unknown';
}
