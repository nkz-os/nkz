/**
 * Test helper: builds the `@/services/weatherReads` module out of the
 * older-style fakes many tests already have (a function per former `api`
 * method that resolves with the body or rejects with the HTTP error), so a
 * test states bodies and errors and the outcome is classified as in production.
 */
import { vi } from 'vitest';
import { isAccessAnswer } from '@/utils/requestFailure';

type Fake = (...args: any[]) => unknown; // eslint-disable-line @typescript-eslint/no-explicit-any

const rowsOf = (body: unknown): unknown[] => {
  if (Array.isArray(body)) return body;
  const { observations, locations } = (body ?? {}) as { observations?: unknown; locations?: unknown };
  const list = observations ?? locations;
  return Array.isArray(list) ? list : [];
};

async function outcome(call: () => unknown, retryAfterOf: (e: unknown) => number) {
  let body: unknown;
  try {
    body = await call();
  } catch (error) {
    if (isAccessAnswer(error)) return { state: 'no_access' };
    if ((error as { response?: { status?: number } })?.response?.status === 404
      || (error as { response?: { status?: number } })?.response?.status === 400) return { state: 'empty', since: null, body: null };
    return { state: 'failed', retryAfter: retryAfterOf(error), at: Date.now() };
  }
  const rows = rowsOf(body);
  if (rows.length > 0) return { state: 'data', rows, body };
  const since = (body as { since?: unknown } | null)?.since;
  return { state: 'empty', since: typeof since === 'string' ? since : null, body: body ?? null };
}

export async function adaptWeatherReads(fakes: { parcel?: Fake; latest?: Fake; observations?: Fake; locations?: Fake }) {
  const actual = await vi.importActual<typeof import('@/services/weatherReads')>('@/services/weatherReads');
  const none = () => Promise.resolve({ observations: [] });
  return {
    ...actual,
    readWeatherLocations: () => outcome(() => (fakes.locations ?? none)(), actual.retryAfterOf),
    readParcelWeather: (id: string, q: { source?: string; dataType?: string; limit?: number } = {}) =>
      outcome(() => (fakes.parcel ?? none)(id, { source: q.source, data_type: q.dataType, limit: q.limit }), actual.retryAfterOf),
    readLatestObservations: (q: { municipalityCode: string; source?: string; dataType?: string }) =>
      outcome(() => (fakes.latest ?? none)({ municipality_code: q.municipalityCode, source: q.source, data_type: q.dataType }), actual.retryAfterOf),
    readObservations: (q: { municipalityCode: string; source?: string; dataType?: string; startDate?: string; limit?: number }) =>
      outcome(() => (fakes.observations ?? none)({
        municipality_code: q.municipalityCode, source: q.source, data_type: q.dataType, start_date: q.startDate, limit: q.limit,
      }), actual.retryAfterOf),
  };
}
