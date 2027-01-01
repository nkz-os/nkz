/**
 * Reads of the weather service that say what happened instead of hiding it.
 *
 * The older helpers in `api.ts` answer an empty list for any failure, so a
 * service that is down looks like an account with no data. Each read here ends
 * in one of four outcomes the screen can tell apart:
 *
 *   data       the service answered with rows
 *   empty      the service answered and has nothing (`since`: start of what it read, when it says so)
 *   failed     5xx, a timeout or the network, `at` that moment; `retryAfter` seconds before asking again makes sense
 *   no_access  401/403: the session or the role, not the weather; asking again does not fix it
 *
 * Works against a service that sends neither `since` nor `retry_after`.
 */
import api from './api';
import { isAccessAnswer } from '@/utils/requestFailure';

/** Longer than the worst case of the service (it gives up by itself first), far shorter than the general timeout. */
export const WEATHER_TIMEOUT_MS = 15_000;
/** Wait before a retry when the service does not say one. */
export const DEFAULT_RETRY_AFTER_S = 30;
/** A wait the service states is honoured up to here; more is treated as this. */
const MAX_RETRY_AFTER_S = 300;

export interface WeatherRow {
  observed_at?: string;
  [key: string]: unknown;
}

export type WeatherRead<B = unknown> =
  | { state: 'data'; rows: WeatherRow[]; body: B }
  | { state: 'empty'; since: string | null; body: B | null }
  | { state: 'failed'; retryAfter: number; at: number }
  | { state: 'no_access' };

const isRecord = (v: unknown): v is Record<string, unknown> => v !== null && typeof v === 'object' && !Array.isArray(v);

/** Seconds to wait stated in the BODY of a failure (the header does not reach a page on another origin). */
export function retryAfterOf(error: unknown): number {
  const data = (error as { response?: { data?: unknown } } | null)?.response?.data;
  const stated = isRecord(data) ? data.retry_after : undefined;
  if (typeof stated !== 'number' || !Number.isFinite(stated) || stated <= 0) return DEFAULT_RETRY_AFTER_S;
  return Math.min(Math.ceil(stated), MAX_RETRY_AFTER_S);
}

function statusOf(error: unknown): number | null {
  const status = (error as { response?: { status?: unknown } } | null)?.response?.status;
  return typeof status === 'number' ? status : null;
}

async function read<B>(url: string, params: Record<string, unknown>, list = 'observations'): Promise<WeatherRead<B>> {
  let body: unknown;
  try {
    const response = await api.get(url, { params, timeout: WEATHER_TIMEOUT_MS });
    body = response.data;
  } catch (error) {
    if (isAccessAnswer(error)) return { state: 'no_access' };
    // "No such parcel", or one without a location (400), is an answer with nothing in it, not a service that is down.
    const status = statusOf(error);
    if (status === 404 || status === 400) return { state: 'empty', since: null, body: null };
    return { state: 'failed', retryAfter: retryAfterOf(error), at: Date.now() };
  }
  const record = isRecord(body) ? body : {};
  const listed = record[list];
  const rows = Array.isArray(listed) ? (listed.filter(isRecord) as WeatherRow[]) : [];
  if (rows.length > 0) return { state: 'data', rows, body: body as B };
  const since = typeof record.since === 'string' && record.since !== '' ? record.since : null;
  return { state: 'empty', since, body: (isRecord(body) ? body : null) as B | null };
}

/** Undefined and empty values never travel: the service reads an empty code as "no filter". */
function clean(params: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ''));
}

export interface PlaceQuery {
  municipalityCode: string;
  source?: string;
  dataType?: string;
}

/**
 * Latest observation of each station of a municipality, newest first.
 * The municipality is required: without it the service answers the latest of
 * every station of the organisation, which is the weather of somewhere else.
 */
export function readLatestObservations(query: PlaceQuery): Promise<WeatherRead> {
  if (!query.municipalityCode) return Promise.resolve({ state: 'empty', since: null, body: null });
  return read('/api/weather/observations/latest', clean({
    municipality_code: query.municipalityCode, source: query.source, data_type: query.dataType,
  }));
}

export interface ObservationsQuery extends PlaceQuery {
  startDate?: string;
  endDate?: string;
  limit?: number;
}

export function readObservations(query: ObservationsQuery): Promise<WeatherRead> {
  if (!query.municipalityCode) return Promise.resolve({ state: 'empty', since: null, body: null });
  return read('/api/weather/observations', clean({
    municipality_code: query.municipalityCode, source: query.source, data_type: query.dataType,
    start_date: query.startDate, end_date: query.endDate, limit: query.limit,
  }));
}

export interface ParcelWeatherBody {
  parcel_id?: string;
  municipality_code?: string;
  municipality_name?: string;
  downscaling?: unknown;
  observations?: WeatherRow[];
  [key: string]: unknown;
}

/**
 * Weather of a parcel. The FIRST row is its current reading whatever the
 * limit. Do not pick the newest date: for a parcel without a linked station
 * the service answers a row per day from today onwards, so that is a forecast.
 */
export function readParcelWeather(
  parcelId: string, query: { source?: string; dataType?: string; limit?: number } = {},
): Promise<WeatherRead<ParcelWeatherBody>> {
  return read<ParcelWeatherBody>(`/api/weather/parcel/${encodeURIComponent(parcelId)}`, clean({
    source: query.source, data_type: query.dataType, limit: query.limit,
  }));
}

/** The places the organisation configured for its weather; the primary one is its home. */
export function readWeatherLocations(): Promise<WeatherRead> {
  return read('/api/weather/locations', {}, 'locations');
}

/** Older than this, a reading is shown with its date in view. */
export const STALE_AFTER_MS = 48 * 60 * 60 * 1000;

/** Whether a reading is old enough to say so. A row without a readable time is not called old. */
export function isStale(row: { observed_at?: unknown } | null | undefined, now: number): boolean {
  const at = typeof row?.observed_at === 'string' ? Date.parse(row.observed_at) : NaN;
  return Number.isFinite(at) && now - at > STALE_AFTER_MS;
}
