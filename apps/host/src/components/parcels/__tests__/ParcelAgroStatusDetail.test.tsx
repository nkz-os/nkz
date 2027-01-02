import { describe, it, expect, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { ParcelAgroStatusDetail } from '../ParcelAgroStatusDetail';

const getParcelAgroStatus = vi.fn();
vi.mock('@/services/api', () => ({ default: { getParcelAgroStatus: (...a: unknown[]) => getParcelAgroStatus(...a) } }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k} ${JSON.stringify(o)}` : k), i18n: { language: 'en' } }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
const modules = vi.hoisted(() => ({ status: {} as Record<string, string> }));
vi.mock('@/hooks/useModuleStatus', () => ({ useModuleStatus: (id: string) => modules.status[id] ?? 'installed' }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn() } }));

describe('ParcelAgroStatusDetail', () => {
  it('shows a neutral message, never the body of a failed response', async () => {
    const detail = "Failed to connect to upstream: HTTPConnectionPool(host='internal-svc', port=8000)";
    getParcelAgroStatus.mockRejectedValue({ message: 'Request failed with status code 502', response: { data: { error: detail } } });
    render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    expect(await screen.findByText('parcelAgroStatus.load_error')).toBeInTheDocument();
    expect(screen.queryByText(/internal-svc|HTTPConnectionPool|status code 502/)).not.toBeInTheDocument();
  });

  it('names every state and label through the translations, none in a fixed language', async () => {
    getParcelAgroStatus.mockResolvedValue({
      source_confidence: 'SENSOR_REAL',
      timestamp: '2026-12-01T10:00:00Z',
      semaphores: { spraying: 'optimal', workability: 'too_wet', irrigation: 'deficit' },
      metrics: { temperature: 12.3, humidity: 60, delta_t: 4.2, water_balance: -3.5, moisture: 31, wind_speed: 2 },
    });
    const { container } = render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    expect(await screen.findByText('parcelAgroStatus.title')).toBeInTheDocument();
    for (const key of ['spraying_optimal', 'workability_too_wet', 'irrigation_deficit', 'detailed', 'temperature', 'humidity', 'water_balance', 'source_sensor']) {
      expect(screen.getByText(`parcelAgroStatus.${key}`)).toBeInTheDocument();
    }
    expect(screen.getByText(/parcelAgroStatus\.water_balance_3d \{"value":"-3\.5/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/Pulverización|Tempero|Riego|Métricas|Temperatura|Humedad|Actualizado|Sin datos|Suelo/);
  });

  it('names each figure after its own origin', async () => {
    getParcelAgroStatus.mockResolvedValue({
      source_confidence: 'SENSOR_REAL', weather: { sources: { temperature: 'SENSOR_REAL', humidity: 'WEATHER-OBS' } },
      semaphores: { spraying: 'optimal', workability: 'optimal', irrigation: 'satisfied' }, metrics: { temperature: 12.3, humidity: 60 },
    });
    render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    expect(await screen.findByText('parcelAgroStatus.temperature')).toBeInTheDocument();
    expect(screen.getByText('weather.humidity_day_mean')).toBeInTheDocument();
    expect(screen.queryByText('parcelAgroStatus.humidity')).not.toBeInTheDocument();
  });

  it('says why an indicator was not calculated and keeps the others', async () => {
    getParcelAgroStatus.mockResolvedValue({
      source_confidence: 'WEATHER-OBS', weather_status: 'ok', closed_days_status: 'unavailable',
      semaphores: { spraying: 'unknown', workability: 'optimal', irrigation: 'unknown' }, metrics: { spraying_reason: 'no_wind' },
    });
    render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    expect(await screen.findByText('weather.agro_panel.conditions.no_wind')).toBeInTheDocument();
    expect(screen.getByText('weather.agro_panel.conditions.weather_not_read')).toBeInTheDocument();
    expect(screen.getByText('parcelAgroStatus.workability_optimal')).toBeInTheDocument();
  });

  it('says the soil module is not active only when that is known', async () => {
    getParcelAgroStatus.mockResolvedValue({
      source_confidence: 'WEATHER-OBS', weather_status: 'ok', closed_days_status: 'ok', soil_status: 'no_data',
      semaphores: { spraying: 'optimal', workability: 'unknown', irrigation: 'satisfied' },
      metrics: { wind_speed: 1, workability_reason: 'soil_thresholds_missing' },
    });
    for (const [state, text] of [['missing', 'no_soil_module'], ['unavailable', 'no_soil_limits'], ['loading', 'no_soil_limits']]) {
      modules.status = { soil: state };
      const { unmount } = render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
      expect(await screen.findByText(`weather.agro_panel.conditions.${text}`)).toBeInTheDocument();
      unmount();
    }
    modules.status = {};
  });

  it('drops the answer of the parcel shown before', async () => {
    const status = (spraying: string) => ({ semaphores: { spraying, workability: 'optimal', irrigation: 'satisfied' }, metrics: { wind_speed: 2 } });
    let late: (v: unknown) => void = () => {};
    getParcelAgroStatus.mockImplementation((id: string) => (id.endsWith('p1') ? new Promise((resolve) => { late = resolve; }) : Promise.resolve(status('not_suitable'))));
    const { rerender } = render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    rerender(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p2" />);
    await screen.findByText('parcelAgroStatus.spraying_not_suitable');
    await act(async () => { late(status('optimal')); });
    expect(screen.getByText('parcelAgroStatus.spraying_not_suitable')).toBeInTheDocument();
  });

  it('asks again when the person says so, after the wait', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getParcelAgroStatus.mockReset();
    getParcelAgroStatus.mockRejectedValueOnce({ response: { status: 503, data: { retry_after: 5 } } });
    getParcelAgroStatus.mockResolvedValue({ semaphores: { spraying: 'unknown', workability: 'optimal', irrigation: 'satisfied' }, metrics: {} });
    render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    await screen.findByText('parcelAgroStatus.load_error');
    expect(screen.getByRole('button')).toBeDisabled();
    await act(async () => { vi.advanceTimersByTime(6_000); });
    expect(getParcelAgroStatus).toHaveBeenCalledTimes(1);
    fireEvent.click(await screen.findByRole('button', { name: 'retry' }, { timeout: 4000 }));
    expect(await screen.findByText('parcelAgroStatus.workability_optimal')).toBeInTheDocument();
    vi.useRealTimers();
  });
});
