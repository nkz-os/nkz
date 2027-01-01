/**
 * The weather card and the agronomic panel on one page: what they ask the
 * weather service between them, and what a person sees when it has nothing
 * or cannot be asked. Requests go through the real `weatherReads`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { WeatherWidget } from '../WeatherWidget';
import { WeatherAgroPanel } from '../WeatherAgroPanel';
import { WeatherPageReadsProvider } from '@/hooks/WeatherPageReadsProvider';

const get = vi.hoisted(() => vi.fn());
const listParcels = vi.hoisted(() => vi.fn());
const getLocations = vi.hoisted(() => vi.fn());

vi.mock('@/services/api', () => ({
  default: {
    get: (...args: unknown[]) => get(...args),
    listParcels: (...args: unknown[]) => listParcels(...args),
    getParcelAgroStatus: () => Promise.resolve(null),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
    getWeatherLocations: (...args: unknown[]) => getLocations(...args),
    searchMunicipalities: () => Promise.resolve([]),
  },
}));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({
    t: (key: string, params?: Record<string, unknown>) => (params?.seconds !== undefined ? `${key}:${params.seconds}` : key),
    language: 'en',
  }),
}));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() } }));

const LATEST = '/api/weather/observations/latest';
const SERIES = '/api/weather/observations';
const PARCEL = 'urn:ngsi-ld:AgriParcel:acme:p1';
const parcelUrl = `/api/weather/parcel/${encodeURIComponent(PARCEL)}`;
const httpError = (status: number, data?: unknown) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
const row = { observed_at: new Date().toISOString(), temp_avg: 11.5, humidity_avg: 60, wind_speed_ms: 2 };

/** What each URL answers: a body, or an error to reject with. */
let answers: Record<string, () => unknown>;
const asked = (url: string) => get.mock.calls.filter((call) => call[0] === url).length;

const page = (props: { municipalityCode?: string } = {}) => render(
  <WeatherPageReadsProvider owner="acme:u1">
    <WeatherWidget {...props} />
    <WeatherAgroPanel {...props} />
  </WeatherPageReadsProvider>,
);
const settle = async () => { await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); }); };

beforeEach(() => {
  localStorage.clear();
  [get, listParcels, getLocations].forEach((mock) => { mock.mockReset(); });
  answers = {};
  get.mockImplementation((url: string) => {
    const answer = answers[url];
    if (!answer) return Promise.resolve({ data: { observations: [] } });
    try { return Promise.resolve({ data: answer() }); } catch (error) { return Promise.reject(error); }
  });
  listParcels.mockImplementation(() => Promise.resolve([]));
  getLocations.mockImplementation(() => Promise.resolve([]));
});
afterEach(() => { vi.useRealTimers(); });

describe('two weather cards on one page', () => {
  it('ask once for the latest reading of a municipality, and once for the lists', async () => {
    answers[LATEST] = () => ({ observations: [row] });
    page({ municipalityCode: '00001' });
    await screen.findAllByText(/11\.5/);
    await settle();
    expect(asked(LATEST)).toBe(1);
    expect(listParcels).toHaveBeenCalledTimes(1);
    expect(getLocations).toHaveBeenCalledTimes(1);
  });

  it('ask nothing by municipality when there are parcels: the parcel list decides first', async () => {
    localStorage.setItem('weatherAgroPanel_municipality', JSON.stringify({ code: '00001', name: 'Demo' }));
    let release: (parcels: unknown[]) => void = () => undefined;
    listParcels.mockImplementation(() => new Promise((resolve) => { release = resolve; }));
    answers[parcelUrl] = () => ({ observations: [row], municipality_code: '00001' });
    page();
    await settle();
    expect(get).not.toHaveBeenCalled();
    await act(async () => { release([{ id: PARCEL, name: 'North' }]); });
    await waitFor(() => expect(asked(parcelUrl)).toBeGreaterThan(0));
    await settle();
    expect(asked(LATEST)).toBe(0);
    expect(asked(SERIES)).toBe(0);
  });

  it('ask nothing at all with no parcel and no municipality, and invite to choose', async () => {
    page();
    await screen.findByText('weather.no_data');
    await settle();
    expect(get).not.toHaveBeenCalled();
    expect(screen.queryByText('weather.unavailable')).toBeNull();
    expect(screen.queryByText('weather.no_recent_data')).toBeNull();
  });
});

describe('a weather service that cannot be asked', () => {
  it('is said as such in both cards, waits what the service asked for, and never asks again by itself', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers[LATEST] = () => { throw httpError(503, { error: 'x', retry_after: 45 }); };
    page({ municipalityCode: '00001' });
    await waitFor(() => expect(screen.getAllByText('weather.unavailable')).toHaveLength(2));
    const buttons = () => screen.getAllByRole('button', { name: /^(weather\.retry_in:\d+|retry)$/ }) as HTMLButtonElement[];
    expect(buttons().every((button) => button.disabled)).toBe(true);
    // The wait the service stated (45 s), not the default (30 s); a slow machine may already have counted some down.
    const left = Number(buttons()[0].textContent?.split(':')[1]);
    expect(left).toBeGreaterThan(30);
    expect(left).toBeLessThanOrEqual(45);

    // The refresh icons would be a way round the wait: they are off while the notice carries the retry.
    const icons = [...document.querySelectorAll('svg.lucide-refresh-cw')].map((svg) => svg.closest('button') as HTMLButtonElement);
    expect(icons).toHaveLength(2);
    expect(icons.every((icon) => icon.disabled)).toBe(true);

    await act(async () => { vi.advanceTimersByTime(120_000); });
    expect(asked(LATEST)).toBe(1);
    await waitFor(() => expect(buttons().every((button) => !button.disabled && button.textContent === 'retry')).toBe(true), { timeout: 4000 });

    answers[LATEST] = () => ({ observations: [row] });
    fireEvent.click(buttons()[0]);
    await screen.findAllByText(/11\.5/);
    expect(asked(LATEST)).toBe(2);
    expect(screen.queryByText('weather.unavailable')).toBeNull();
  });

  it.each([
    ['the 500 of the older service, without a wait', () => httpError(500, { error: 'Database error' })],
    ['a 502 of the gateway', () => httpError(502, '<html></html>')],
    ['a request cut by the timeout', () => Object.assign(new Error('timeout'), { code: 'ECONNABORTED' })],
  ])('is said the same for %s', async (_name, failure) => {
    answers[LATEST] = () => { throw failure(); };
    page({ municipalityCode: '00001' });
    await waitFor(() => expect(screen.getAllByText('weather.unavailable')).toHaveLength(2));
    expect(screen.getAllByText('weather.retry_in:30').length).toBe(2);
    expect(screen.queryByText('weather.no_data')).toBeNull();
  });

  it('is not asked for another place when the parcel reading fails', async () => {
    localStorage.setItem('weatherAgroPanel_municipality', JSON.stringify({ code: '00001', name: 'Demo' }));
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => { throw httpError(503, { retry_after: 30 }); };
    page({ municipalityCode: '00001' });
    await waitFor(() => expect(screen.getAllByText('weather.unavailable')).toHaveLength(2));
    await settle();
    expect(asked(LATEST)).toBe(0);
    expect(asked(SERIES)).toBe(0);
  });

  it('does not call a refusal of access a failure of the weather', async () => {
    answers[LATEST] = () => { throw httpError(403); };
    page({ municipalityCode: '00001' });
    await settle(); await settle();
    expect(screen.queryByText('weather.unavailable')).toBeNull();
  });
});

describe('a weather service with nothing to say', () => {
  it('says since when, when the service tells', async () => {
    answers[LATEST] = () => ({ observations: [], since: '2026-12-25T15:27:12+00:00' });
    answers[SERIES] = () => ({ observations: [], count: 0, since: '2026-12-25T15:27:12+00:00' });
    page({ municipalityCode: '00001' });
    await waitFor(() => expect(screen.getAllByText('weather.no_data_since')).toHaveLength(2));
    expect(screen.queryByText('weather.unavailable')).toBeNull();
    expect(screen.queryByRole('button', { name: 'retry' })).toBeNull();
  });

  it('says "no recent data" to the older service, which does not tell since when', async () => {
    page({ municipalityCode: '00001' });
    await waitFor(() => expect(screen.getAllByText('weather.no_recent_data')).toHaveLength(2));
  });

  it('looks at the municipality when the parcel answers with nothing, once for both cards', async () => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [] });
    answers[LATEST] = () => ({ observations: [row] });
    page({ municipalityCode: '00001' });
    await screen.findAllByText(/11\.5/);
    await settle();
    expect(asked(LATEST)).toBe(1);
  });

  it('never asks for the latest reading without a municipality', async () => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [] });
    page();
    await waitFor(() => expect(screen.getAllByText('weather.no_recent_data')).toHaveLength(2));
    expect(asked(LATEST)).toBe(0);
    expect(asked(SERIES)).toBe(0);
  });
});
