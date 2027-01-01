/**
 * WeatherWidget — wind tile. Observations carry wind speed in m/s and the
 * tile shows km/h; calm (0) is a value and a missing speed is "N/A".
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { WeatherWidget } from '../WeatherWidget';

const mockGetParcels = vi.fn();
const mockGetParcelWeather = vi.fn();
const mockGetLatest = vi.fn();
const mockGetObservations = vi.fn();
const mockGetLocations = vi.fn();

vi.mock('@/services/api', () => ({
  default: {
    listParcels: (...args: unknown[]) => mockGetParcels(...args),
    getParcelWeather: (...args: unknown[]) => mockGetParcelWeather(...args),
    getLatestWeatherObservations: (...args: unknown[]) => mockGetLatest(...args),
    getWeatherObservations: (...args: unknown[]) => mockGetObservations(...args),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
    getWeatherLocations: (...args: unknown[]) => mockGetLocations(...args),
  },
}));

// The card reads through `weatherReads`; the fakes above state the bodies and the errors.
vi.mock('@/services/weatherReads', async () => (await import('@/__tests__/weatherReadsAdapter')).adaptWeatherReads({
  parcel: (...args: unknown[]) => mockGetParcelWeather(...args),
  latest: (...args: unknown[]) => mockGetLatest(...args),
  observations: (...args: unknown[]) => mockGetObservations(...args),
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
    mockGetLocations.mockResolvedValue([]);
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

    it('keeps the parcel reading: no other place is asked for while the parcel list decides', async () => {
      // A late answer for another place used to replace the parcel's reading with "no data".
      let answerLocations: (value: unknown[]) => void = () => undefined;
      mockGetLocations.mockReturnValue(new Promise((resolve) => { answerLocations = resolve; }));
      mockGetParcels.mockResolvedValue([{ id: 'urn:ngsi-ld:AgriParcel:test-tenant:p1', name: 'North' }]);
      mockGetParcelWeather.mockImplementation((_id: string, params: { data_type: string }) =>
        Promise.resolve({ observations: params.data_type === 'HISTORY' ? [observation({ wind_speed_ms: 3.2 })] : [] }));
      render(<WeatherWidget />);
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('12 km/h'));

      await act(async () => { answerLocations([]); });
      expect(screen.getByText('weather.wind')).toBeTruthy();
      expect(mockGetLocations).not.toHaveBeenCalled();
    });

    it('shows the latest parcel asked for, even if an earlier one answers after it', async () => {
      const slow: Array<(value: unknown) => void> = [];
      mockGetParcelWeather.mockImplementation((id: string, params: { data_type: string }) => {
        const answer = { observations: params.data_type === 'HISTORY'
          ? [observation({ wind_speed_ms: id.endsWith(':a') ? 10 : 3.2 })] : [] };
        return id.endsWith(':a') ? new Promise((resolve) => { slow.push(() => resolve(answer)); }) : Promise.resolve(answer);
      });
      const { rerender } = render(<WeatherWidget parcelId="urn:ngsi-ld:AgriParcel:test-tenant:a" />);
      await waitFor(() => expect(slow).toHaveLength(2));
      rerender(<WeatherWidget parcelId="urn:ngsi-ld:AgriParcel:test-tenant:b" />);
      const tile = await windTile();
      await waitFor(() => expect(tile).toHaveTextContent('12 km/h'));

      await act(async () => { slow.forEach((answer) => answer(undefined)); });
      expect(await windTile()).toHaveTextContent('12 km/h');
      expect(screen.queryByText('36 km/h')).toBeNull();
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

    it('words a failure in the user language, without the text of the response', async () => {
      mockGetLatest.mockRejectedValue(Object.assign(new Error('Request failed with status code 500'),
        { response: { status: 500, data: { detail: 'weather-api: relation telemetry_events does not exist' } } }));
      render(<WeatherWidget municipalityCode="31201" municipalityName="Demo" />);
      expect(await screen.findByText('weather.unavailable')).toBeTruthy();
      expect(screen.queryByText(/weather-api|telemetry_events|status code/)).toBeNull();
    });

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
