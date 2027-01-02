/**
 * Regression: the broker answers the station read with wrapped attributes
 * ({ type, value }). The station list drew the wrapped name as it came and the
 * whole weather page fell; the dashboard card expected the wrapped form. The
 * read now hands plain values to every consumer, whichever form arrives.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));

vi.mock('axios', () => {
  const client = {
    get,
    post: vi.fn(),
    patch: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});

vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string) => key, language: 'en' }),
}));

import { api, clearApiCache } from '@/services/api';
import { WeatherStationsList } from '../WeatherStationsList';
import { WeatherStationsCard } from '../dashboard/WeatherStationsCard';

const ID = 'urn:ngsi-ld:WeatherObserved:acme:w1';

const WRAPPED = {
  id: ID,
  type: 'WeatherObserved',
  name: { type: 'Property', value: 'North station' },
  temperature: { type: 'Property', value: 21.4, observedAt: '2026-06-15T09:51:00Z' },
  humidity: { type: 'Property', value: 63 },
  windSpeed: { type: 'Property', value: 2.5 },
  location: { type: 'GeoProperty', value: { type: 'Point', coordinates: [-1.6, 42.8] } },
};

const PLAIN = {
  id: ID,
  type: 'WeatherObserved',
  name: 'North station',
  temperature: 21.4,
  humidity: 63,
  windSpeed: 2.5,
};

function serve(entity: unknown) {
  get.mockImplementation(async (_url: string, cfg: { params: { offset?: number } }) =>
    (cfg.params.offset ?? 0) > 0 ? { data: [] } : { data: [entity] });
}

describe('weather stations: wrapped and plain answers', () => {
  beforeEach(() => {
    get.mockReset();
    clearApiCache();
  });

  it.each([
    ['wrapped', WRAPPED],
    ['plain', PLAIN],
  ])('the read hands out a plain name and plain readings (%s answer)', async (_form, entity) => {
    serve(entity);
    const [station] = await api.listWeatherStations();
    expect(station.name).toBe('North station');
    expect(station.readings).toMatchObject({ temperature: 21.4, humidity: 63, windSpeed: 2.5 });
  });

  it('leaves out a reading whose attribute holds neither text nor a number', async () => {
    serve({
      id: ID,
      type: 'WeatherObserved',
      name: { type: 'LanguageProperty', languageMap: { en: 'North station' } },
      temperature: { type: 'Property', value: { unit: 'CEL' } },
      humidity: { type: 'Property', value: null },
      windSpeed: { type: 'Property', value: '2.5' },
    });
    const [station] = await api.listWeatherStations();
    expect(station.name).toBe('Weather Station');
    expect(station.readings).toEqual({ temperature: undefined, humidity: undefined, pressure: undefined, windSpeed: 2.5, observedAt: undefined });
    render(<WeatherStationsList />);
    await waitFor(() => expect(screen.getByText('9.0 km/h')).toBeInTheDocument());
    expect(screen.getAllByText('—')).toHaveLength(2);
    expect(screen.queryByText(/object/i)).not.toBeInTheDocument();
  });

  it('keeps the location as it arrives', async () => {
    serve(WRAPPED);
    const [station] = await api.listWeatherStations();
    expect(station.location).toEqual(WRAPPED.location);
  });

  it.each([
    ['wrapped', WRAPPED],
    ['plain', PLAIN],
  ])('the station list draws the name and the readings (%s answer)', async (_form, entity) => {
    serve(entity);
    render(<WeatherStationsList />);
    await waitFor(() => expect(screen.getByText('North station')).toBeInTheDocument());
    expect(screen.getByText('21.4°C')).toBeInTheDocument();
    expect(screen.getByText('63%')).toBeInTheDocument();
  });

  it('the dashboard card shows the station name, not its id', async () => {
    serve(WRAPPED);
    const stations = await api.listWeatherStations();
    render(<WeatherStationsCard weatherStations={stations} canManageDevices={false} onOpenWizard={() => undefined} />);
    expect(screen.getByText('North station')).toBeInTheDocument();
    expect(screen.queryByText(ID)).not.toBeInTheDocument();
  });
});

describe('weather stations: no reading is ever made up', () => {
  beforeEach(() => {
    get.mockReset();
    clearApiCache();
  });

  it('hands out only the readings the station carries, and a zero as a value', async () => {
    serve({ id: ID, type: 'WeatherObserved', name: 'North station', temperature: { type: 'Property', value: 0 }, windSpeed: 0 });
    const [station] = await api.listWeatherStations();
    expect(station.readings).toEqual({ temperature: 0, humidity: undefined, pressure: undefined, windSpeed: 0, observedAt: undefined });
  });

  it('reads humidity and pressure under their standard names too', async () => {
    serve({
      id: ID, type: 'WeatherObserved', name: 'North station',
      relativeHumidity: { type: 'Property', value: 58 }, atmosphericPressure: { type: 'Property', value: 1002.5 },
    });
    const [station] = await api.listWeatherStations();
    expect(station.readings).toMatchObject({ humidity: 58, pressure: 1002.5 });
    expect(station.readings?.temperature).toBeUndefined();
  });

  it('says when the readings were taken: their newest time, else the time of the observation', async () => {
    serve({
      ...WRAPPED,
      humidity: { type: 'Property', value: 63, observedAt: '2026-06-15T10:05:00Z' },
      dateObserved: { type: 'Property', value: '2026-06-14T00:00:00Z' },
    });
    expect((await api.listWeatherStations())[0].readings?.observedAt).toBe('2026-06-15T10:05:00Z');
    clearApiCache();
    serve({ ...PLAIN, dateObserved: { type: 'Property', value: { '@type': 'DateTime', '@value': '2026-06-14T08:00:00Z' } } });
    expect((await api.listWeatherStations())[0].readings?.observedAt).toBe('2026-06-14T08:00:00Z');
    clearApiCache();
    serve({ ...PLAIN, dateObserved: 'not a date' });
    expect((await api.listWeatherStations())[0].readings?.observedAt).toBeUndefined();
  });

  it('the list keeps a station without readings and shows a dash for each, never a number', async () => {
    serve({ id: ID, type: 'WeatherObserved', name: 'North station' });
    render(<WeatherStationsList />);
    await waitFor(() => expect(screen.getByText('North station')).toBeInTheDocument());
    expect(screen.getAllByText('—')).toHaveLength(3);
    expect(screen.queryByText(/°C|%|km\/h/)).not.toBeInTheDocument();
  });

  it('the list shows zero degrees and calm wind as values, and the time of the reading', async () => {
    serve({
      id: ID, type: 'WeatherObserved', name: 'North station',
      temperature: { type: 'Property', value: 0, observedAt: '2026-06-15T09:51:00Z' }, windSpeed: 0,
    });
    render(<WeatherStationsList />);
    await waitFor(() => expect(screen.getByText('0.0°C')).toBeInTheDocument());
    expect(screen.getByText('0.0 km/h')).toBeInTheDocument();
    expect(screen.getAllByText('—')).toHaveLength(1);
    const when = new Date('2026-06-15T09:51:00Z').toLocaleString(['en', 'es'], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    expect(screen.getByText(when)).toBeInTheDocument();
  });
});

describe('weather stations: what the service writes for a parcel', () => {
  // The names and plain form the broker returns today; figures of the day, not of this moment.
  const PARCEL_STATION = {
    id: 'urn:ngsi-ld:WeatherObserved:acme:parcel-p1',
    type: 'WeatherObserved',
    name: 'virtual North plot',
    dateObserved: { '@type': 'DateTime', '@value': '2026-06-15T10:15:00Z' },
    dailySummary: false,
    airTemperature: 5.51,
    tempCurrent: 9,
    humidity: 80,
    windSpeed: 5.7,
  };

  beforeEach(() => {
    get.mockReset();
    clearApiCache();
  });

  it('reads the temperature under its standard name, before the older one, with its time', async () => {
    serve(PARCEL_STATION);
    expect((await api.listWeatherStations())[0].readings?.temperature).toBe(5.51);
    clearApiCache();
    serve({ ...WRAPPED, airTemperature: { type: 'Property', value: 7, observedAt: '2026-06-15T11:00:00Z' } });
    expect((await api.listWeatherStations())[0].readings).toMatchObject({ temperature: 7, observedAt: '2026-06-15T11:00:00Z' });
  });

  it('names its figures as what they are: means of the day and wind forecast', async () => {
    serve(PARCEL_STATION);
    render(<WeatherStationsList />);
    await waitFor(() => expect(screen.getByText('5.5°C')).toBeInTheDocument());
    for (const key of ['weather.temperature_day_mean', 'weather.humidity_day_mean', 'weather.wind_forecast_23h']) {
      expect(screen.getByText(key)).toBeInTheDocument();
    }
    expect(screen.queryByText('weather.temperature')).not.toBeInTheDocument();
  });

  it('adds no field of its own to the station: the viewer lists every field as a property', async () => {
    serve(PARCEL_STATION);
    expect(Object.keys((await api.listWeatherStations())[0]).sort()).toEqual(['id', 'location', 'name', 'readings', 'type']);
  });

  it('a station that measures keeps the plain names', async () => {
    serve(WRAPPED);
    render(<WeatherStationsList />);
    await waitFor(() => expect(screen.getByText('weather.temperature')).toBeInTheDocument());
    expect(screen.getByText('weather.humidity')).toBeInTheDocument();
    expect(screen.getByText('weather.wind')).toBeInTheDocument();
    expect(screen.queryByText(/day_mean|23h/)).not.toBeInTheDocument();
  });
});
