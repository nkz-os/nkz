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
