/**
 * The agronomic status of a parcel, read so that "not known" stays apart from
 * a value. The service answers 200 also when it could not read the weather, and
 * says so in `weather_status` / `closed_days_status`: that is a failure worth
 * asking again, with a status whose other parts still hold.
 */
import api, { type AgroStatusResponse } from './api';
import { isAccessAnswer } from '@/utils/requestFailure';
import { DEFAULT_RETRY_AFTER_S, retryAfterOf } from './weatherReads';

export type AgroRead =
  | { state: 'data'; status: AgroStatusResponse }
  /** All of it, or the part the status itself says it could not read. */
  | { state: 'failed'; status: AgroStatusResponse | null; retryAfter: number; at: number }
  /** Not for this role, no such parcel, or no status in the answer: asking again does not change it. */
  | { state: 'none' };

export async function readAgroStatus(parcelId: string): Promise<AgroRead> {
  let status: AgroStatusResponse | null;
  try {
    status = await api.getParcelAgroStatus(parcelId);
  } catch (error) {
    const code = (error as { response?: { status?: number } } | null)?.response?.status;
    if (isAccessAnswer(error) || code === 404 || code === 400) return { state: 'none' };
    return { state: 'failed', status: null, retryAfter: retryAfterOf(error), at: Date.now() };
  }
  if (!status?.semaphores) return { state: 'none' };
  if (status.weather_status === 'unavailable' || status.closed_days_status === 'unavailable') {
    return { state: 'failed', status, retryAfter: DEFAULT_RETRY_AFTER_S, at: Date.now() };
  }
  return { state: 'data', status };
}
