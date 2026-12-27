/**
 * WeatherWidget — wind tile. Observations carry wind speed in m/s and the
 * tile shows km/h; calm (0) is a value and a missing speed is "N/A".
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { WeatherWidget } from '../WeatherWidget';

const mockGetParcels = vi.fn();
const mockGetParcelWeather = vi.fn();
const mockGetLatest = vi.fn();
const mockGetObservations = vi.fn();

vi.mock('@/services/api', () => ({
  default: {
    listParcels: (...args: unknown[]) => mockGetParcels(...args),
    getParcelWeather: (...args: unknown[]) => mockGetParcelWeather(...args),
    getLatestWeatherObservations: (...args: unknown[]) => mockGetLatest(...args),
    getWeatherObservations: (...args: unknown[]) => mockGetObservations(...args),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
    getWeatherLocations: () => Promise.resolve([]),
  },
}));

vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string) => key }),
}));

vi.mock('@/hooks/useTenantHomeLocation', () => ({
  useTenantHomeLocation: () => ({ location: null, loading: false, error: null }),
}));

const observation = (wind: Record<string, unknown>) => ({
  observed_at: '2026-06-15T09:00:00Z',
  temp_avg: 24.3,
  humidity_avg: 52,
  pressure_hpa: 1013,
  ...wind,
});

const windTile = async () => {
  const label = await screen.findByText('weather.wind');
  return label.closest('div')!.parentElement as HTMLElement;
};

describe('WeatherWidget wind tile', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetParcels.mockResolvedValue([]);
    mockGetObservations.mockResolvedValue({ observations: [], count: 0 });
  });

  describe('parcel route', () => {
    const renderWith = (wind: Record<string, unknown>) => {
      mockGetParcelWeather.mockImplementation((_id: string, params: { data_type: string }) =>
        Promise.resolve({
          observations: params.data_type === 'HISTORY' ? [observation(wind)] : [],
        }),
      );
      render(<WeatherWidget parcelId="urn:ngsi-ld:AgriParcel:test-tenant:p1" />);
    };

    it('shows the observed speed converted from m/s to km/h', async () => {
      renderWith({ wind_speed_ms: 3.2, wind_direction_deg: 225 });
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('12 km/h'));
      expect(tile).not.toHaveTextContent('N/A km/h');
    });

    it('reports the same reading it shows, for the page header', async () => {
      const onCurrentChange = vi.fn();
      mockGetParcelWeather.mockImplementation((_id: string, params: { data_type: string }) =>
        Promise.resolve({ observations: params.data_type === 'HISTORY' ? [observation({ wind_speed_ms: 3.2 })] : [] }));
      render(<WeatherWidget parcelId="urn:ngsi-ld:AgriParcel:test-tenant:p1" onCurrentChange={onCurrentChange} />);
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('12 km/h'));
      await waitFor(() => expect(onCurrentChange).toHaveBeenLastCalledWith(
        { state: 'ready', tempC: 24.3, windKmh: 12, precipMm: null }));
    });

    it('shows calm wind as 0 km/h, not as missing', async () => {
      renderWith({ wind_speed_ms: 0, wind_direction_deg: 225 });
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('0 km/h'));
      expect(tile).not.toHaveTextContent('N/A km/h');
    });

    it('shows N/A when the observation has no wind speed', async () => {
      renderWith({});
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('N/A km/h'));
    });
  });

  describe('municipality route', () => {
    const renderWith = (wind: Record<string, unknown>) => {
      mockGetLatest.mockResolvedValue([observation(wind)]);
      render(<WeatherWidget municipalityCode="31201" municipalityName="Demo" />);
    };

    it('shows the observed speed converted from m/s to km/h', async () => {
      renderWith({ wind_speed_ms: 5, wind_direction_deg: 90 });
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('18 km/h'));
    });

    it('shows calm wind as 0 km/h, not as missing', async () => {
      renderWith({ wind_speed_ms: 0 });
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('0 km/h'));
      expect(tile).not.toHaveTextContent('N/A km/h');
    });

    it('shows N/A when the observation has no wind speed', async () => {
      renderWith({});
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('N/A km/h'));
    });
  });
});
