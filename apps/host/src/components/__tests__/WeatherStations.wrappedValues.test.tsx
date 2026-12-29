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

  it('falls back to the defaults when an attribute holds neither text nor a number', async () => {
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
    expect(station.readings).toEqual({ temperature: 0, humidity: 0, pressure: 1013, windSpeed: 2.5 });
    render(<WeatherStationsList />);
    await waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(1));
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
