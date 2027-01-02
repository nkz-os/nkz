/**
 * The weather card and the agronomic panel on one page: what they ask the
 * weather service between them, and what a person sees when it has nothing
 * or cannot be asked. Requests go through the real `weatherReads`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { WeatherWidget } from '../WeatherWidget';
import { WeatherAgroPanel } from '../WeatherAgroPanel';
import { WeatherPageReadsProvider } from '@/hooks/WeatherPageReadsProvider';

const get = vi.hoisted(() => vi.fn());
const listParcels = vi.hoisted(() => vi.fn());
const agroStatus = vi.hoisted(() => vi.fn());

vi.mock('@/components/weather/useMissingModules', () => ({ useMissingModules: () => ({}) }));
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

describe('the lights of the agronomic panel', () => {
  const C = 'weather.agro_panel.conditions.';
  const metrics = { wind_speed: 2, delta_t: 4, water_balance: 1.5, moisture: 20 };
  const judged = { spraying: 'optimal', workability: 'optimal', irrigation: 'satisfied' };
  const unknown = { spraying: 'unknown', workability: 'unknown', irrigation: 'unknown' };
  /** The green, yellow and red icons of the three boxes. */
  const coloured = () => document.querySelectorAll('.bg-nkz-success-soft.border-2, .bg-nkz-warning-soft.border-2, .bg-nkz-danger-soft.border-2').length;
  const withParcel = async (status: unknown, reading: Record<string, unknown> = {}) => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [{ ...row, ...reading }] });
    agroStatus.mockImplementation(() => (status instanceof Error ? Promise.reject(status) : Promise.resolve(status)));
    page();
    await screen.findByText('weather.agro_panel.balance_3_days');
    await settle();
  };

  it('work with a service that sends none of the new fields', async () => {
    await withParcel({ semaphores: judged, metrics });
    expect(screen.getByText(`${C}spraying_optimal`)).toBeTruthy();
    expect(screen.getByText('+1.5 mm')).toBeTruthy();
    expect(coloured()).toBe(3);
  });

  const DAY_NAMES = ['weather.temperature_day_mean', 'weather.humidity_day_mean'];
  it('the card and the panel name computed figures as what they are', async () => {
    await withParcel({ semaphores: judged, metrics, weather: { sources: { wind_speed: 'WEATHER-OBS' } } }, { source: 'OPEN-METEO' });
    DAY_NAMES.forEach((name) => expect(screen.getByText(name)).toBeTruthy());
    expect(screen.getAllByText('weather.wind_forecast_23h')).toHaveLength(2);
    expect(screen.queryByText('weather.agro_panel.wind')).toBeNull();
  });

  it('wind measured by a sensor keeps its plain name in the panel, beside a computed card', async () => {
    await withParcel({ semaphores: judged, metrics, weather: { sources: { wind_speed: 'SENSOR_REAL' } } }, { source: 'OPEN-METEO' });
    expect(screen.getByText('weather.agro_panel.wind')).toBeTruthy();
    expect(screen.getAllByText('weather.wind_forecast_23h')).toHaveLength(1);
  });

  it('says nothing special of figures whose origin is not stated', async () => {
    await withParcel({ semaphores: judged, metrics });
    ['weather.temperature', 'weather.humidity', 'weather.wind', 'weather.agro_panel.wind'].forEach((name) => expect(screen.getByText(name)).toBeTruthy());
  });

  const balance = () => screen.getByText('weather.agro_panel.balance_3_days').parentElement as HTMLElement;

  it('never judge here what the service did not, however good the reading looks', async () => {
    await withParcel(httpError(500), { wind_speed_ms: 1, delta_t: 5, precip_mm: 9, eto_mm: 1 });
    expect(screen.getAllByText(`${C}weather_not_read`)).toHaveLength(3);
    expect(coloured()).toBe(0);
    expect(balance()).toHaveTextContent('—');
    expect(balance()).not.toHaveTextContent('mm');
  });

  it('say they are being calculated until the service answers', async () => {
    agroStatus.mockImplementation(() => new Promise(() => {}));
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [row] });
    page();
    expect(await screen.findAllByText(`${C}calculating`)).toHaveLength(3);
    expect(coloured()).toBe(0);
  });

  it('ask for a parcel when there is only a municipality, whose wind and Delta T are still shown', async () => {
    answers[LATEST] = () => ({ observations: [{ ...row, delta_t: 5 }] });
    page({ municipalityCode: '00001' });
    expect(await screen.findAllByText(`${C}needs_parcel`)).toHaveLength(3);
    expect(screen.getByText('5.0°C')).toBeTruthy();
    expect(coloured()).toBe(0);
    expect(get.mock.calls.filter((call) => call[0] === SERIES && call[1].params.data_type === 'HISTORY')).toHaveLength(0);
  });

  it('when the weather could not be read, say so, keep what was judged and can be asked again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await withParcel({ weather_status: 'unavailable', closed_days_status: 'unavailable', semaphores: { ...unknown, workability: 'too_wet' }, metrics: { moisture: 40 } });
    expect(screen.getAllByText(`${C}weather_not_read`)).toHaveLength(2);
    expect(screen.getByText(`${C}workability_too_wet`)).toBeTruthy();
    agroStatus.mockImplementation(() => Promise.resolve({ weather_status: 'ok', semaphores: judged, metrics }));
    await act(async () => { vi.advanceTimersByTime(31_000); });
    fireEvent.click(await screen.findByRole('button', { name: 'retry' }, { timeout: 4000 }));
    await screen.findByText(`${C}spraying_optimal`);
    expect(screen.queryByText(`${C}weather_not_read`)).toBeNull();
  });

  it('only the irrigation is missing when only the closed days could not be read', async () => {
    await withParcel({ weather_status: 'ok', closed_days_status: 'unavailable', semaphores: { ...judged, irrigation: 'unknown' }, metrics: { ...metrics, water_balance: null } });
    expect(screen.getAllByText(`${C}weather_not_read`)).toHaveLength(1);
    expect(screen.getByText(`${C}spraying_optimal`)).toBeTruthy();
    expect(balance()).toHaveTextContent('—');
    expect(balance()).not.toHaveTextContent('mm');
  });

  it('say there is no data yet when there is none', async () => {
    await withParcel({ weather_status: 'no_data', closed_days_status: 'no_data', semaphores: unknown, metrics: null });
    expect(screen.getAllByText(`${C}no_data_yet`)).toHaveLength(2);
    expect(screen.getByText(`${C}incomplete_days`)).toBeTruthy();
    expect(screen.queryByText('retry')).toBeNull();
  });

  it('are shown, each with what it waits for, on a parcel that never had any weather', async () => {
    const never = { weather_status: 'no_data', closed_days_status: 'no_data', soil_status: 'no_data', semaphores: unknown, metrics: null };
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    agroStatus.mockImplementation(() => Promise.resolve(never));
    answers[parcelUrl] = () => ({ observations: [] });
    page();
    expect(await screen.findAllByText(`${C}no_data_yet`)).toHaveLength(2);
    expect(screen.getByText(`${C}incomplete_days`)).toBeTruthy();
  });

  it('wait for nothing when the reading of the parcel failed', async () => {
    const never = { weather_status: 'no_data', closed_days_status: 'no_data', semaphores: unknown, metrics: null };
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    agroStatus.mockImplementation(() => Promise.resolve(never));
    answers[parcelUrl] = () => { throw Object.assign(new Error('x'), { response: { status: 503 } }); };
    page();
    expect((await screen.findAllByText('weather.unavailable')).length).toBeGreaterThan(0);
    await settle();
    expect(screen.queryByText(`${C}no_data_yet`)).toBeNull();
  });

  it('give the reason of the service, and a general text for a reason not known here', async () => {
    await withParcel({ semaphores: unknown, metrics: { spraying_reason: 'no_wind', irrigation_reason: 'incomplete_days', workability_reason: 'constructor' } });
    for (const key of ['no_wind', 'incomplete_days', 'not_calculated']) expect(screen.getByText(C + key)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/constructor/);
  });

  it('do not call the spraying good without a wind, as an older service does', async () => {
    await withParcel({ semaphores: judged, metrics: { ...metrics, wind_speed: null } });
    expect(screen.getByText(`${C}no_wind`)).toBeTruthy();
    expect(screen.queryByText(`${C}spraying_optimal`)).toBeNull();
    expect(coloured()).toBe(2);
  });

  it('keep a "do not treat" without a wind', async () => {
    await withParcel({ semaphores: { ...judged, spraying: 'not_suitable' }, metrics: { ...metrics, wind_speed: null } });
    expect(screen.getByText(`${C}spraying_not_suitable`)).toBeTruthy();
  });

  it('date a judgement made with an old reading', async () => {
    await withParcel({ semaphores: judged, metrics, weather: { observed_at: new Date(Date.now() - 4 * 86_400_000).toISOString() } });
    expect(screen.getByText('weather.reading_from')).toBeTruthy();
  });

  it('date a reading the service calls old, and say up to when the balance goes', async () => {
    await withParcel({
      semaphores: { ...judged, spraying: 'unknown' }, metrics: { ...metrics, spraying_reason: 'old_reading', balance_until: '2026-12-30' },
      weather: { observed_at: new Date(Date.now() - 5 * 3_600_000).toISOString() },
    });
    expect(screen.getByText(`${C}old_reading`)).toBeTruthy();
    expect(screen.getByText('weather.reading_from')).toBeTruthy();
    expect(screen.getByText(/weather\.agro_panel\.balance_until/)).toBeTruthy();
  });

  it('do not carry the date of an older reading when the judgement is recent', async () => {
    await withParcel(
      { semaphores: judged, metrics, weather: { observed_at: new Date().toISOString() } },
      { observed_at: new Date(Date.now() - 4 * 86_400_000).toISOString() },
    );
    // Only the weather card, whose values are those of the old reading.
    expect(screen.getAllByText('weather.reading_from')).toHaveLength(1);
  });

  it('can be asked again when there is no reading and the status failed', async () => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    agroStatus.mockImplementation(() => Promise.reject(httpError(503, { retry_after: 5 })));
    page();
    expect(await screen.findByText('weather.unavailable')).toBeTruthy();
    expect(screen.getByRole('button', { name: /weather\.retry_in:/ })).toBeTruthy();
  });

  it('say that gusts were not looked at only beside a judgement', async () => {
    await withParcel({ semaphores: judged, metrics: { ...metrics, spraying_missing: ['wind_gusts'] } });
    expect(screen.getByText(`${C}spraying_optimal`)).toBeTruthy();
    expect(screen.getByText(`${C}no_gusts`)).toBeTruthy();
  });

  it('say that rain is expected today when that is why not to treat', async () => {
    await withParcel({ semaphores: { ...judged, spraying: 'not_suitable' }, metrics: { ...metrics, spraying_reason: 'rain_forecast', rain_forecast_mm: 3.24 } });
    expect(screen.getByText(`${C}spraying_not_suitable`)).toBeTruthy();
    expect(screen.getByText(`${C}rain_forecast (3.2 mm)`)).toBeTruthy();
  });

  it('say that the rain forecast is missing, and no reason of their own for a code they do not know', async () => {
    await withParcel({ semaphores: { ...judged, spraying: 'unknown' }, metrics: { ...metrics, spraying_reason: 'no_rain_forecast', spraying_missing: ['rain_forecast'] } });
    expect(screen.getByText(`${C}no_rain_forecast`)).toBeTruthy();
    cleanup();
    await withParcel({ semaphores: { ...judged, spraying: 'unknown' }, metrics: { ...metrics, spraying_reason: 'some_new_code' } });
    expect(screen.getByText(`${C}not_calculated`)).toBeTruthy();
  });

  it('say that it is too windy beside the state the service sends, with its limit only when it comes', async () => {
    await withParcel({ semaphores: { ...judged, spraying: 'caution' }, metrics: { ...metrics, spraying_reason: 'wind_speed', spraying_wind_limit_ms: 3 } });
    expect(screen.getByText(`${C}spraying_caution`)).toBeTruthy();
    expect(screen.getByText(`${C}wind_above`)).toBeTruthy();
    cleanup();
    await withParcel({ semaphores: { ...judged, spraying: 'not_suitable' }, metrics: { ...metrics, spraying_reason: 'wind_speed' } });
    expect(screen.getByText(`${C}too_windy`)).toBeTruthy();
    expect(screen.queryByText(`${C}wind_above`)).toBeNull();
  });

  it('say that the soil could not be read, only for the workability, and can be asked again', async () => {
    await withParcel({ soil_status: 'unavailable', semaphores: { ...judged, workability: 'unknown' }, metrics: { ...metrics, workability_reason: null } });
    expect(screen.getByText(`${C}soil_not_read`)).toBeTruthy();
    expect(screen.getByText(`${C}spraying_optimal`)).toBeTruthy();
    expect(screen.getByText(/retry_in/)).toBeTruthy();
    expect(screen.getByText('weather.agro_panel.partly_read')).toBeTruthy();
    expect(screen.queryByText('weather.unavailable')).toBeNull();
  });

  it('say that a thermal inversion could not be ruled out', async () => {
    await withParcel({ semaphores: { ...judged, spraying: 'unknown' }, metrics: { ...metrics, spraying_reason: 'no_inversion_data' } });
    expect(screen.getByText(`${C}no_inversion_data`)).toBeTruthy();
  });

  it('do not add the gusts to a spraying that was not judged', async () => {
    await withParcel({ semaphores: unknown, metrics: { spraying_reason: 'no_rain', spraying_missing: ['precipitation', 'wind_gusts'] } });
    expect(screen.getByText(`${C}no_rain`)).toBeTruthy();
    expect(screen.queryByText(`${C}no_gusts`)).toBeNull();
  });

  it('show a null Delta T and wind as not known, and a wind of 0 as 0', async () => {
    await withParcel({ semaphores: unknown, metrics: { delta_t: null, wind_speed: 0 } }, { delta_t: null });
    expect(screen.getAllByText('0 km/h')).toHaveLength(1);
    expect(screen.queryByText('N/A')).toBeNull();
  });
});

describe('the forecast of a day without temperatures', () => {
  it('is not 0 degrees', async () => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [{ ...row, temp_avg: null, temp_max: null, temp_min: null }] });
    page();
    await screen.findByText('weather.forecast_5_days');
    expect(screen.queryByText('0°')).toBeNull();
    expect(screen.queryAllByText('N/A°')).toHaveLength(0);
  });
});

describe('the rain of the forecast', () => {
  const forecastOf = async (rain: Record<string, unknown>) => {
    listParcels.mockImplementation(() => Promise.resolve([{ id: PARCEL, name: 'North' }]));
    answers[parcelUrl] = () => ({ observations: [{ ...row, ...rain }] });
    page();
    await screen.findByText('weather.forecast_5_days');
  };

  it('is the probability and the millimetres the service gives', async () => {
    await forecastOf({ precip_mm: 3, precip_probability: 94 });
    expect(screen.getByText(/94%/)).toBeTruthy();
    expect(screen.getByText('3.0 mm')).toBeTruthy();
  });

  it('has no probability, nor a clear sky, when the service gives none', async () => {
    await forecastOf({ precip_mm: null, precip_probability: null });
    expect(screen.queryByText(/💧/)).toBeNull();
    expect(screen.queryByText(/Despejado|Lluvia/)).toBeNull();
  });

  it('is not asked for a municipality, which has none, and says so', async () => {
    answers[LATEST] = () => ({ observations: [row] });
    page({ municipalityCode: '00001' });
    expect(await screen.findByText(/weather\.forecast_needs_parcel/)).toBeTruthy();
    expect(asked(SERIES)).toBe(0);
  });
});
