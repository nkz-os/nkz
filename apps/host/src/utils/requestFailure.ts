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

type Translate = (key: string, params?: Record<string, unknown>) => string;

/** What failed, then why, both in the user's language. */
function sentence(what: string): string {
  const subject = what.trim();
  return /[.!?…]$/.test(subject) ? subject : `${subject}.`;
}

export function failureText(t: Translate, what: string, reason: FailureReason): string {
  return `${sentence(what)} ${t(`failure.${reason}`)}`;
}

/**
 * The reason a rejection states for the user: only of a request the server
 * understood and refused (400, 409, 422), a short plain sentence in `error`
 * or `detail`, without markup. A failure of the server or of the network never has one:
 * what those carry is internal detail.
 */
export function statedReason(error: unknown): string | null {
  const reason = failureReason(error);
  if (reason !== 'invalid' && reason !== 'conflict') return null;
  const data = (error as { response?: { data?: unknown } }).response?.data;
  if (data === null || typeof data !== 'object') return null;
  const { error: text, detail } = data as { error?: unknown; detail?: unknown };
  const stated = [text, detail].find((v) => typeof v === 'string' && v.trim() !== '') as string | undefined;
  // Markup is a page of some proxy, not a sentence for the user.
  return stated !== undefined && stated.length <= 200 && !stated.includes('<') ? stated.trim() : null;
}

/**
 * The message to show for a failed request: `what` is the already translated
 * sentence of the action that failed. The text of the response and of the
 * error can carry internal detail: it goes to the log of the caller, never here.
 * With `withStatedReason`, a refusal the server explains (see statedReason)
 * shows that explanation in place of the general reason; `'conflict'` limits
 * that to a 409. `whenInvalid` and `whenConflict` are already translated
 * sentences that stand for a 400 or 422, and for a 409, where the server's own
 * words must not be shown.
 */
export function failureMessage(
  t: Translate, error: unknown, what: string,
  options: { withStatedReason?: boolean | 'conflict'; whenInvalid?: string; whenConflict?: string } = {},
): string {
  const reason = failureReason(error);
  const mayState = options.withStatedReason === true
    || (options.withStatedReason === 'conflict' && reason === 'conflict');
  const stated = mayState ? statedReason(error) : null;
  if (stated !== null) return `${sentence(what)} ${stated}`;
  if (reason === 'invalid' && options.whenInvalid !== undefined) return `${sentence(what)} ${options.whenInvalid}`;
  if (reason === 'conflict' && options.whenConflict !== undefined) return `${sentence(what)} ${options.whenConflict}`;
  return failureText(t, what, reason);
}
