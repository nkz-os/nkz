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
const agroStatus = vi.hoisted(() => vi.fn());

vi.mock('@/services/api', () => ({
  default: {
    get: (...args: unknown[]) => get(...args),
    listParcels: (...args: unknown[]) => listParcels(...args),
    getParcelAgroStatus: (...args: unknown[]) => agroStatus(...args),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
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
const LOCATIONS = '/api/weather/locations';
const PARCEL = 'urn:ngsi-ld:AgriParcel:acme:p1';
const parcelUrl = `/api/weather/parcel/${encodeURIComponent(PARCEL)}`;
const httpError = (status: number, data?: unknown) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
const row = { observed_at: new Date().toISOString(), temp_avg: 11.5, humidity_avg: 60, wind_speed_ms: 2 };

/** What each URL answers: a body, or an error to reject with. */
let answers: Record<string, () => unknown>;
const askedOtherThanLocations = () => get.mock.calls.map((call) => call[0]).filter((url) => url !== LOCATIONS);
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
  [get, listParcels, agroStatus].forEach((mock) => { mock.mockReset(); });
  answers = {};
  get.mockImplementation((url: string) => {
    const answer = answers[url];
    if (!answer) return Promise.resolve({ data: { observations: [] } });
    try { return Promise.resolve({ data: answer() }); } catch (error) { return Promise.reject(error); }
  });
  listParcels.mockImplementation(() => Promise.resolve([]));
  agroStatus.mockImplementation(() => Promise.resolve(null));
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
    expect(asked(LOCATIONS)).toBe(1);
  });

  it('ask nothing by municipality when there are parcels: the parcel list decides first', async () => {
    localStorage.setItem('weatherAgroPanel_municipality:acme:u1', JSON.stringify({ code: '00001', name: 'Demo' }));
    let release: (parcels: unknown[]) => void = () => undefined;
    listParcels.mockImplementation(() => new Promise((resolve) => { release = resolve; }));
    answers[parcelUrl] = () => ({ observations: [row], municipality_code: '00001' });
    page();
    await settle();
    expect(askedOtherThanLocations()).toEqual([]);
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
    expect(askedOtherThanLocations()).toEqual([]);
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
    localStorage.setItem('weatherAgroPanel_municipality:acme:u1', JSON.stringify({ code: '00001', name: 'Demo' }));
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
    await waitFor(() => expect(asked(LATEST)).toBe(1));
    await settle();
    expect(screen.getByText('weather.no_data')).toBeTruthy();
    expect(screen.queryByText('weather.unavailable')).toBeNull();
    expect(screen.queryByText('weather.no_recent_data')).toBeNull();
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

describe('another organisation or person on the same page', () => {
  const cards = (owner: string) => (
    <WeatherPageReadsProvider owner={owner}><WeatherWidget /><WeatherAgroPanel /></WeatherPageReadsProvider>
  );

  it('sees neither the parcel nor the reading of the previous one, with no button pressed', async () => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [row] });
    const { rerender } = render(cards('acme:u1'));
    await screen.findAllByText(/11\.5/);
    expect(screen.getAllByText('North').length).toBeGreaterThan(0);

    listParcels.mockImplementation(() => Promise.resolve([]));
    rerender(cards('demo-coop:u9'));
    expect(screen.queryByText('North')).toBeNull();
    expect(screen.queryByText(/11\.5/)).toBeNull();
    await screen.findByText('weather.no_data');
    await settle();
    expect(screen.queryByText('North')).toBeNull();
    expect(screen.queryByText(/11\.5/)).toBeNull();
    expect(listParcels).toHaveBeenCalledTimes(2);
  });

  it('is not given the municipality the previous one chose on this browser', async () => {
    localStorage.setItem('weatherAgroPanel_municipality:acme:u1', JSON.stringify({ code: '00001', name: 'Demo' }));
    render(cards('demo-coop:u9'));
    await screen.findByText('weather.no_data');
    await settle();
    expect(askedOtherThanLocations()).toEqual([]);
  });
});

describe('the home of an organisation without parcels', () => {
  const home = { is_primary: true, latitude: 42.8, longitude: -1.6, municipality_code: '00001', municipality_name: 'Demo' };

  it('is asked again on retry after a failure, and then both cards read its municipality', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers[LOCATIONS] = () => { throw httpError(503, { retry_after: 5 }); };
    page();
    await waitFor(() => expect(screen.getAllByText('weather.unavailable')).toHaveLength(2));
    expect(asked(LOCATIONS)).toBe(1);

    answers[LOCATIONS] = () => ({ locations: [home] });
    answers[LATEST] = () => ({ observations: [row] });
    await act(async () => { vi.advanceTimersByTime(6_000); });
    fireEvent.click((await screen.findAllByRole('button', { name: 'retry' }, { timeout: 4000 }))[0]);
    await screen.findAllByText(/11\.5/);
    await waitFor(() => expect(screen.queryByText('weather.unavailable')).toBeNull());
    expect(asked(LOCATIONS)).toBe(2);
    expect(asked(LATEST)).toBe(1);
  });

  it('is not asked again on a retry when it was answered', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers[LOCATIONS] = () => ({ locations: [home] });
    answers[LATEST] = () => { throw httpError(503, { retry_after: 5 }); };
    page();
    await waitFor(() => expect(screen.getAllByText('weather.unavailable')).toHaveLength(2));
    await act(async () => { vi.advanceTimersByTime(6_000); });
    fireEvent.click((await screen.findAllByRole('button', { name: 'retry' }, { timeout: 4000 }))[0]);
    await waitFor(() => expect(asked(LATEST)).toBe(2));
    await settle();
    expect(asked(LOCATIONS)).toBe(1);
  });
});

describe('what the two cards ask about a parcel', () => {
  beforeEach(() => { listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }])); });

  it('is its recent weather once and its forecast once', async () => {
    answers[parcelUrl] = () => ({ observations: [row] });
    page();
    await screen.findAllByText(/11\.5/);
    await settle();
    const types = get.mock.calls.filter((call) => call[0] === parcelUrl).map((call) => call[1].params.data_type).sort();
    expect(types).toEqual(['FORECAST', 'HISTORY']);
  });

  it('shows the first row as the current reading, not the newest date: later rows can be a forecast', async () => {
    const later = new Date(Date.now() + 10 * 86_400_000).toISOString();
    answers[parcelUrl] = () => ({ observations: [row, { ...row, observed_at: later, temp_avg: 33.3 }] });
    page();
    await screen.findAllByText(/11\.5/);
    expect(screen.queryByText('33.3°C')).toBeNull();
  });

  it('dates an old reading in both cards', async () => {
    answers[parcelUrl] = () => ({ observations: [{ ...row, observed_at: new Date(Date.now() - 4 * 86_400_000).toISOString() }] });
    page();
    await waitFor(() => expect(screen.getAllByText('weather.reading_from')).toHaveLength(2));
  });

  it('of a parcel without a location is "no data", not a service that is down', async () => {
    answers[parcelUrl] = () => { throw httpError(400, { error: 'Parcel has no resolvable location' }); };
    page();
    await waitFor(() => expect(screen.getAllByText('weather.no_recent_data')).toHaveLength(2));
    expect(screen.queryByText('weather.unavailable')).toBeNull();
  });
});

describe('a current reading whose history fails', () => {
  it('stays on the agronomic panel, which says the history is missing and can ask for it again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers[LATEST] = () => ({ observations: [row] });
    get.mockImplementation((url: string, config: { params: Record<string, unknown> }) => {
      if (url === SERIES && config.params.data_type === 'HISTORY' && historyDown) return Promise.reject(httpError(503, { retry_after: 5 }));
      if (url === SERIES) return Promise.resolve({ data: { observations: [row] } });
      return Promise.resolve({ data: url === LATEST ? { observations: [row] } : {} });
    });
    let historyDown = true;
    page({ municipalityCode: '00001' });
    await screen.findByText('weather.history_unavailable');
    expect(screen.queryByText('weather.unavailable')).toBeNull();
    historyDown = false;
    await act(async () => { vi.advanceTimersByTime(6_000); });
    fireEvent.click(await screen.findByRole('button', { name: 'retry' }, { timeout: 4000 }));
    await waitFor(() => expect(screen.queryByText('weather.history_unavailable')).toBeNull());
    expect(asked(LATEST)).toBe(1);
  });
});

describe('choosing a parcel', () => {
  const SOUTH = 'urn:ngsi-ld:AgriParcel:acme:p2';
  const urlOf = (id: string) => `/api/weather/parcel/${encodeURIComponent(id)}`;
  const two = [{ id: PARCEL, name: 'North' }, { id: SOUTH, name: 'South' }];
  /** The card's own subtitle, not the entries of an open list. */
  const names = (name: string) => screen.queryAllByText(name, { selector: 'p' }).length;
  const chooseInPanel = (from: string, to: string) => {
    fireEvent.click(screen.getByRole('button', { name: from }));
    fireEvent.click(screen.getByRole('button', { name: to }));
  };
  const chooseInCard = (to: string) => {
    fireEvent.click(screen.getByRole('button', { name: 'weather.change_parcel' }));
    fireEvent.click(screen.getAllByRole('button', { name: to })[0]);
  };

  beforeEach(() => {
    listParcels.mockImplementation(() => Promise.resolve(two));
    answers[parcelUrl] = () => ({ observations: [row] });
    answers[urlOf(SOUTH)] = () => ({ observations: [{ ...row, temp_avg: 22.5 }] });
  });

  it('in the panel moves the card: its name and its reading together', async () => {
    page();
    await screen.findAllByText(/11\.5/);
    expect(names('North')).toBe(2);
    chooseInPanel('North', 'South');
    expect(names('North')).toBe(0);
    expect(screen.queryByText(/11\.5/)).toBeNull();
    await screen.findAllByText(/22\.5/);
    expect(names('South')).toBe(2);
  });

  it('on a page that also gives a parcel, the last choice wins in both cards', async () => {
    render(
      <WeatherPageReadsProvider owner="acme:u1">
        <WeatherWidget parcelId={PARCEL} /><WeatherAgroPanel parcelId={PARCEL} />
      </WeatherPageReadsProvider>,
    );
    await screen.findAllByText(/11\.5/);
    chooseInPanel('North', 'South');
    await screen.findAllByText(/22\.5/);
    expect(names('South')).toBe(2);
    chooseInCard('North');
    await screen.findAllByText(/11\.5/);
    expect(names('North')).toBe(2);
    expect(screen.queryByText(/22\.5/)).toBeNull();
  });

  it('drops the previous parcel\'s reading and field status when they arrive last', async () => {
    let lateReading: (value: unknown) => void = () => {};
    let lateStatus: (value: unknown) => void = () => {};
    get.mockImplementation((url: string) => {
      if (url === parcelUrl) return new Promise((resolve) => { const before = lateReading; lateReading = (v) => { before(v); resolve(v); }; });
      return Promise.resolve({ data: url === urlOf(SOUTH) ? { observations: [{ ...row, temp_avg: 22.5 }] } : {} });
    });
    const status = (workability: string) => ({ semaphores: { spraying: 'optimal', workability, irrigation: 'satisfied' }, metrics: {} });
    agroStatus.mockImplementation((id: string) => (id === SOUTH
      ? Promise.resolve(status('optimal')) : new Promise((resolve) => { lateStatus = resolve; })));
    page();
    await waitFor(() => expect(names('North')).toBe(2));
    await waitFor(() => expect(agroStatus).toHaveBeenCalledWith(PARCEL));
    chooseInPanel('North', 'South');
    await screen.findAllByText(/22\.5/);
    await waitFor(() => expect(agroStatus).toHaveBeenCalledWith(SOUTH));
    await settle();
    const shown = document.body.textContent;
    await act(async () => { lateReading({ data: { observations: [row] } }); lateStatus(status('too_wet')); });
    await settle();
    expect(document.body.textContent).toBe(shown);
  });

  it('keeps the field status of the parcel while a refresh is under way', async () => {
    const status = { semaphores: { spraying: 'optimal', workability: 'too_wet', irrigation: 'satisfied' }, metrics: {} };
    agroStatus.mockImplementation(() => Promise.resolve(status));
    page();
    await screen.findAllByText(/11\.5/);
    await settle();
    const label = 'weather.agro_panel.conditions.workability_too_wet';
    expect(screen.getByText(label)).toBeTruthy();
    agroStatus.mockImplementation(() => new Promise(() => {}));
    fireEvent.click(document.querySelectorAll('svg.lucide-refresh-cw')[1].closest('button')!);
    await waitFor(() => expect(agroStatus).toHaveBeenCalledTimes(2));
    await settle();
    expect(screen.getByText(label)).toBeTruthy();
  });
});
