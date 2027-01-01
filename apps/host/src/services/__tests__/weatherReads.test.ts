import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('../api', () => ({ default: { get } }));

import {
  DEFAULT_RETRY_AFTER_S, WEATHER_TIMEOUT_MS, isStale, readLatestObservations, readObservations, readParcelWeather,
} from '../weatherReads';

const httpError = (status: number, data?: unknown) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
const place = { municipalityCode: '00001', source: 'OPEN-METEO', dataType: 'HISTORY' };

beforeEach(() => { get.mockReset(); });

describe('what a weather read says happened', () => {
  it('answers the rows of a service that has data', async () => {
    get.mockResolvedValue({ data: { observations: [{ observed_at: '2027-01-01T10:00:00Z', temp_avg: 4 }] } });
    const result = await readLatestObservations(place);
    expect(result).toMatchObject({ state: 'data', rows: [{ temp_avg: 4 }] });
  });

  it('tells "nothing since" apart from "nothing", for the new and the older service', async () => {
    get.mockResolvedValueOnce({ data: { observations: [], since: '2026-12-25T15:27:12+00:00' } });
    expect(await readLatestObservations(place)).toMatchObject({ state: 'empty', since: '2026-12-25T15:27:12+00:00' });
    get.mockResolvedValueOnce({ data: { observations: [] } });
    expect(await readLatestObservations(place)).toMatchObject({ state: 'empty', since: null });
  });

  it('reads the wait from the body of a 503 and never from a header', async () => {
    get.mockImplementation(() => Promise.reject(Object.assign(httpError(503, { error: 'x', retry_after: 45 }), { headers: { 'retry-after': '5' } })));
    expect(await readLatestObservations(place)).toMatchObject({ state: 'failed', retryAfter: 45 });
  });

  it.each([
    ['the 500 of the older service', httpError(500, { error: 'Database error' })],
    ['a 502 of the gateway', httpError(502, '<html>bad gateway</html>')],
    ['a 504 of the gateway', httpError(504)],
    ['a request cut by the timeout', Object.assign(new Error('timeout'), { code: 'ECONNABORTED' })],
    ['no network', Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK', request: {} })],
    ['a wait that is not a number', httpError(503, { retry_after: 'soon' })],
    ['a wait that is not positive', httpError(503, { retry_after: 0 })],
  ])('treats %s as a failure with the default wait', async (_name, error) => {
    get.mockImplementation(() => Promise.reject(error));
    expect(await readLatestObservations(place)).toMatchObject({ state: 'failed', retryAfter: DEFAULT_RETRY_AFTER_S });
  });

  it('caps a wait that would leave the button dead for too long', async () => {
    get.mockImplementation(() => Promise.reject(httpError(503, { retry_after: 86_400 })));
    expect(await readLatestObservations(place)).toMatchObject({ state: 'failed', retryAfter: 300 });
  });

  it.each([401, 403])('does not call a %i a failure of the weather', async (status) => {
    get.mockImplementation(() => Promise.reject(httpError(status)));
    expect(await readLatestObservations(place)).toEqual({ state: 'no_access' });
  });

  it('takes "no such parcel" as an answer with nothing in it', async () => {
    get.mockImplementation(() => Promise.reject(httpError(404)));
    expect(await readParcelWeather('urn:ngsi-ld:AgriParcel:acme:p1')).toMatchObject({ state: 'empty', since: null });
  });

  it('never fails on a body that is not what it expects', async () => {
    get.mockResolvedValueOnce({ data: null });
    expect(await readLatestObservations(place)).toMatchObject({ state: 'empty' });
    get.mockResolvedValueOnce({ data: { observations: 'none' } });
    expect(await readLatestObservations(place)).toMatchObject({ state: 'empty' });
  });
});

describe('what a weather read asks for', () => {
  it('gives each request its own short timeout', async () => {
    get.mockResolvedValue({ data: { observations: [] } });
    await readLatestObservations(place);
    await readObservations({ ...place, limit: 100 });
    await readParcelWeather('urn:ngsi-ld:AgriParcel:acme:p1', { limit: 72 });
    expect(get).toHaveBeenCalledTimes(3);
    for (const call of get.mock.calls) expect(call[1].timeout).toBe(WEATHER_TIMEOUT_MS);
    expect(WEATHER_TIMEOUT_MS).toBe(15_000);
  });

  it('never asks for the latest observations without a municipality', async () => {
    expect(await readLatestObservations({ municipalityCode: '' })).toMatchObject({ state: 'empty' });
    expect(await readObservations({ municipalityCode: '' })).toMatchObject({ state: 'empty' });
    expect(get).not.toHaveBeenCalled();
  });

  it('sends the place and leaves out what has no value', async () => {
    get.mockResolvedValue({ data: { observations: [] } });
    await readObservations({ municipalityCode: '00001', dataType: 'HISTORY', startDate: '2026-12-29', limit: 100 });
    expect(get).toHaveBeenCalledWith('/api/weather/observations', expect.objectContaining({
      params: { municipality_code: '00001', data_type: 'HISTORY', start_date: '2026-12-29', limit: 100 },
    }));
    await readLatestObservations({ municipalityCode: '00001', source: '', dataType: undefined });
    expect(get.mock.calls[1][1].params).toEqual({ municipality_code: '00001' });
    await readParcelWeather('urn:ngsi-ld:AgriParcel:acme:p 1');
    expect(get.mock.calls[2][0]).toBe('/api/weather/parcel/urn%3Angsi-ld%3AAgriParcel%3Aacme%3Ap%201');
  });
});

describe('an old reading', () => {
  const now = Date.parse('2027-01-03T12:00:00Z');
  it('is one observed more than 48 hours ago', () => {
    expect(isStale({ observed_at: '2027-01-01T11:59:00Z' }, now)).toBe(true);
    expect(isStale({ observed_at: '2027-01-01T12:01:00Z' }, now)).toBe(false);
  });
  it('is never claimed of a row without a readable time', () => {
    expect(isStale({}, now)).toBe(false);
    expect(isStale({ observed_at: 'yesterday' }, now)).toBe(false);
    expect(isStale(null, now)).toBe(false);
  });
});
