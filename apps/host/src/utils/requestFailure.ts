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
