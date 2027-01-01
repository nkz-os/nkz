/**
 * Dashboard cards: a failed or timed-out request is shown as an error with a
 * retry, never as the "no parcels" / "nothing configured" empty state. The
 * empty state stays for a correct, empty answer (negative control).
 */
import { useCallback, useState } from 'react';
import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { WeatherWidget, type CurrentConditions } from '../WeatherWidget';
import { WeatherAgroPanel } from '../WeatherAgroPanel';
import { TenantInfoWidget } from '../dashboard/TenantInfoWidget';

const mockGetParcels = vi.fn();
const mockGet = vi.fn();
const mockGetParcelWeather = vi.fn();

vi.mock('@/services/api', () => ({
  default: {
    get: (...args: unknown[]) => mockGet(...args),
    listParcels: (...args: unknown[]) => mockGetParcels(...args),
    getParcelWeather: (...args: unknown[]) => mockGetParcelWeather(...args),
    getParcelAgroStatus: () => Promise.resolve(null),
    getLatestWeatherObservations: () => Promise.resolve([]),
    getWeatherObservations: () => Promise.resolve({ observations: [], count: 0 }),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
    getWeatherLocations: () => Promise.resolve([]),
    searchMunicipalities: () => Promise.resolve([]),
  },
}));

vi.mock('@/services/weatherReads', async () => (await import('@/__tests__/weatherReadsAdapter')).adaptWeatherReads({
  parcel: (...args: unknown[]) => mockGetParcelWeather(...args),
}));

vi.mock('@/services/parcelApi', () => ({
  parcelApi: {},
}));

vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string) => key, language: 'en' }),
}));

vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({ user: { tenant: 'tenant-a', roles: ['Farmer'] }, tenantName: 'tenant-a' }),
}));

vi.mock('@/hooks/useTenantHomeLocation', () => ({
  useTenantHomeLocation: () => ({ location: null, loading: false, error: null }),
}));

const timeout = () => Object.assign(new Error('timeout of 30000ms exceeded'), { code: 'ECONNABORTED' });
const forbidden = () => Object.assign(new Error('Request failed with status code 403'), { response: { status: 403 } });

afterEach(() => { vi.useRealTimers(); });

beforeEach(() => {
  [mockGetParcels, mockGet, mockGetParcelWeather].forEach((m) => m.mockReset());
  mockGetParcelWeather.mockResolvedValue({ observations: [] });
  localStorage.clear();
});

describe('WeatherWidget parcel list', () => {
  it('shows an error with retry when the request fails, and recovers on retry', async () => {
    mockGetParcels.mockRejectedValueOnce(timeout()).mockResolvedValueOnce([]);
    render(<WeatherWidget />);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('weather.parcels_load_failed');
    expect(screen.queryByText('weather.no_data')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    expect(await screen.findByText('weather.no_data')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(mockGetParcels).toHaveBeenCalledTimes(2);
  });

  it('keeps the empty state for a correct empty answer', async () => {
    mockGetParcels.mockResolvedValue([]);
    render(<WeatherWidget />);

    expect(await screen.findByText('weather.no_data')).toBeTruthy();
    expect(screen.queryByText('weather.parcels_load_failed')).toBeNull();
  });
});

describe('WeatherAgroPanel parcel list', () => {
  it('shows an error with retry when the request fails, and recovers on retry', async () => {
    mockGetParcels.mockRejectedValueOnce(timeout()).mockResolvedValueOnce([]);
    render(<WeatherAgroPanel />);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('weather.parcels_load_failed');
    expect(screen.queryByText('weather.agro_panel.no_data_available')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    expect(await screen.findByText('weather.agro_panel.no_data_available')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(mockGetParcels).toHaveBeenCalledTimes(2);
  });

  it('keeps the empty state for a correct empty answer', async () => {
    mockGetParcels.mockResolvedValue([]);
    render(<WeatherAgroPanel />);

    expect(await screen.findByText('weather.agro_panel.no_data_available')).toBeTruthy();
    expect(screen.queryByText('weather.parcels_load_failed')).toBeNull();
  });
});

/** The header and the weather card as the dashboard page wires them: the card asks, the header repeats. */
const HeaderWithCard = () => {
  const [current, setCurrent] = useState<CurrentConditions>({ state: 'loading', tempC: null, windKmh: null, precipMm: null });
  const [reload, setReload] = useState(0);
  const retry = useCallback(() => setReload((n) => n + 1), []);
  return (
    <>
      <header><TenantInfoWidget weather={current} onRetryWeather={retry} /></header>
      <WeatherWidget onCurrentChange={setCurrent} reloadSignal={reload} />
    </>
  );
};
const header = () => within(screen.getByRole('banner'));

describe('TenantInfoWidget weather', () => {
  it('shows an error with retry when the request fails, and recovers on retry', async () => {
    mockGetParcels
      .mockRejectedValueOnce(timeout())
      .mockResolvedValueOnce([{ id: 'urn:ngsi-ld:AgriParcel:tenant-a:p1', name: 'North' }]);
    mockGetParcelWeather.mockImplementation((_id: string, params: { data_type: string }) => Promise.resolve({
      observations: params.data_type === 'HISTORY' ? [{ temp_avg: 18.2, humidity_avg: 60, wind_speed_ms: 2, precip_mm: 0 }] : [],
    }));
    render(<HeaderWithCard />);

    const alert = await header().findByRole('alert');
    expect(alert.textContent).toContain('dashboard.weather_load_failed');
    expect(header().queryByText('dashboard.configure_parcel_weather')).toBeNull();

    fireEvent.click(header().getByRole('button', { name: 'retry' }));
    expect(await header().findByText('18.2°C')).toBeTruthy();
    expect(header().getByText(/7 dashboard\.tenant_info\.wind_unit/)).toBeTruthy();
    expect(header().queryByRole('alert')).toBeNull();
    // One source: the header never asks on its own.
    expect(mockGet).not.toHaveBeenCalled();
  });

  it('shows the error with retry when the weather request itself fails, and recovers on retry', async () => {
    mockGetParcels.mockResolvedValue([{ id: 'urn:ngsi-ld:AgriParcel:tenant-a:p1', name: 'North' }]);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let failing = true;
    mockGetParcelWeather.mockImplementation((_id: string, params: { data_type: string }) => failing
      ? Promise.reject(timeout())
      : Promise.resolve({ observations: params.data_type === 'HISTORY' ? [{ temp_avg: 18.2, wind_speed_ms: 2 }] : [] }));
    render(<HeaderWithCard />);

    const alert = await header().findByRole('alert');
    expect(alert.textContent).toContain('dashboard.weather_load_failed');
    expect(header().queryByText('dashboard.configure_parcel_weather')).toBeNull();

    // The retry waits what the service asked for (30 s when it does not say) before it can be pressed.
    failing = false;
    expect((header().getByRole('button', { name: 'weather.retry_in' }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => { vi.advanceTimersByTime(31_000); });
    // On a loaded machine the button may start its clock after that jump: it then turns on at its next tick.
    fireEvent.click(await header().findByRole('button', { name: 'retry' }, { timeout: 4000 }));
    expect(await header().findByText('18.2°C')).toBeTruthy();
    expect(header().queryByRole('alert')).toBeNull();
  });

  it('keeps the "configure a parcel" hint for a correct empty answer', async () => {
    mockGetParcels.mockResolvedValue([]);
    render(<HeaderWithCard />);

    await waitFor(() => expect(header().getByText('dashboard.configure_parcel_weather')).toBeTruthy());
    expect(header().queryByText('dashboard.weather_load_failed')).toBeNull();
  });
});

describe('a 403 is an answer, not a failure', () => {
  it('WeatherWidget keeps its empty state', async () => {
    mockGetParcels.mockRejectedValue(forbidden());
    render(<WeatherWidget />);

    expect(await screen.findByText('weather.no_data')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('WeatherAgroPanel keeps its empty state', async () => {
    mockGetParcels.mockRejectedValue(forbidden());
    render(<WeatherAgroPanel />);

    expect(await screen.findByText('weather.agro_panel.no_data_available')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('TenantInfoWidget keeps its hint', async () => {
    mockGetParcels.mockRejectedValue(forbidden());
    render(<HeaderWithCard />);

    await waitFor(() => expect(header().getByText('dashboard.configure_parcel_weather')).toBeTruthy());
    expect(header().queryByRole('alert')).toBeNull();
  });

  it('TenantInfoWidget keeps its hint when the weather request is refused', async () => {
    mockGetParcels.mockResolvedValue([{ id: 'urn:ngsi-ld:AgriParcel:tenant-a:p1', name: 'North' }]);
    mockGetParcelWeather.mockRejectedValue(forbidden());
    render(<HeaderWithCard />);

    await waitFor(() => expect(mockGetParcelWeather).toHaveBeenCalled());
    await waitFor(() => expect(header().getByText('dashboard.configure_parcel_weather')).toBeTruthy());
    expect(header().queryByRole('alert')).toBeNull();
  });
});
