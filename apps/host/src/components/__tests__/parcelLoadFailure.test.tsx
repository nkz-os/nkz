/**
 * Dashboard cards: a failed or timed-out request is shown as an error with a
 * retry, never as the "no parcels" / "nothing configured" empty state. The
 * empty state stays for a correct, empty answer (negative control).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { WeatherWidget } from '../WeatherWidget';
import { WeatherAgroPanel } from '../WeatherAgroPanel';
import { TenantInfoWidget } from '../dashboard/TenantInfoWidget';

const mockGetParcels = vi.fn();
const mockParcelApiGetParcels = vi.fn();
const mockGet = vi.fn();

vi.mock('@/services/api', () => ({
  default: {
    get: (...args: unknown[]) => mockGet(...args),
    listParcels: (...args: unknown[]) => mockGetParcels(...args),
    getParcelWeather: () => Promise.resolve({ observations: [] }),
    getParcelAgroStatus: () => Promise.resolve(null),
    getLatestWeatherObservations: () => Promise.resolve([]),
    getWeatherObservations: () => Promise.resolve({ observations: [], count: 0 }),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
    getWeatherLocations: () => Promise.resolve([]),
    searchMunicipalities: () => Promise.resolve([]),
  },
}));

vi.mock('@/services/parcelApi', () => ({
  parcelApi: { listParcels: (...args: unknown[]) => mockParcelApiGetParcels(...args) },
}));

vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string) => key }),
}));

vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({ user: { tenant: 'tenant-a', roles: ['Farmer'] }, tenantName: 'tenant-a' }),
}));

vi.mock('@/hooks/useTenantHomeLocation', () => ({
  useTenantHomeLocation: () => ({ location: null, loading: false, error: null }),
}));

const timeout = () => Object.assign(new Error('timeout of 30000ms exceeded'), { code: 'ECONNABORTED' });
const forbidden = () => Object.assign(new Error('Request failed with status code 403'), { response: { status: 403 } });

beforeEach(() => {
  [mockGetParcels, mockParcelApiGetParcels, mockGet].forEach((m) => m.mockReset());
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
    mockParcelApiGetParcels.mockRejectedValueOnce(timeout()).mockResolvedValueOnce([]);
    render(<WeatherAgroPanel />);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('weather.parcels_load_failed');
    expect(screen.queryByText('weather.agro_panel.no_data_available')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    expect(await screen.findByText('weather.agro_panel.no_data_available')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(mockParcelApiGetParcels).toHaveBeenCalledTimes(2);
  });

  it('keeps the empty state for a correct empty answer', async () => {
    mockParcelApiGetParcels.mockResolvedValue([]);
    render(<WeatherAgroPanel />);

    expect(await screen.findByText('weather.agro_panel.no_data_available')).toBeTruthy();
    expect(screen.queryByText('weather.parcels_load_failed')).toBeNull();
  });
});

describe('TenantInfoWidget weather', () => {
  it('shows an error with retry when the request fails, and recovers on retry', async () => {
    mockGet
      .mockRejectedValueOnce(timeout())
      .mockResolvedValueOnce({ data: { observations: [{ temp_avg: 18.2, humidity_avg: 60, wind_speed_ms: 2, precip_mm: 0 }] } });
    render(<TenantInfoWidget />);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('dashboard.weather_load_failed');
    expect(screen.queryByText('dashboard.configure_parcel_weather')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    expect(await screen.findByText('18°C')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps the "configure a parcel" hint for a correct empty answer', async () => {
    mockGet.mockResolvedValue({ data: { observations: [] } });
    render(<TenantInfoWidget />);

    await waitFor(() => expect(screen.getByText('dashboard.configure_parcel_weather')).toBeTruthy());
    expect(screen.queryByText('dashboard.weather_load_failed')).toBeNull();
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
    mockParcelApiGetParcels.mockRejectedValue(forbidden());
    render(<WeatherAgroPanel />);

    expect(await screen.findByText('weather.agro_panel.no_data_available')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('TenantInfoWidget keeps its hint', async () => {
    mockGet.mockRejectedValue(forbidden());
    render(<TenantInfoWidget />);

    await waitFor(() => expect(screen.getByText('dashboard.configure_parcel_weather')).toBeTruthy());
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
