import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ParcelAgroStatusDetail } from '../ParcelAgroStatusDetail';

const getParcelAgroStatus = vi.fn();
vi.mock('@/services/api', () => ({ default: { getParcelAgroStatus: (...a: unknown[]) => getParcelAgroStatus(...a) } }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k} ${JSON.stringify(o)}` : k), i18n: { language: 'en' } }),
}));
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
      metrics: { temperature: 12.3, humidity: 60, delta_t: 4.2, water_balance: -3.5, moisture: 31 },
    });
    const { container } = render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    expect(await screen.findByText('parcelAgroStatus.title')).toBeInTheDocument();
    for (const key of ['spraying_optimal', 'workability_too_wet', 'irrigation_deficit', 'detailed', 'temperature', 'humidity', 'water_balance', 'source_sensor']) {
      expect(screen.getByText(`parcelAgroStatus.${key}`)).toBeInTheDocument();
    }
    expect(screen.getByText(/parcelAgroStatus\.water_balance_3d \{"value":"-3\.5/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/Pulverización|Tempero|Riego|Métricas|Temperatura|Humedad|Actualizado|Sin datos|Suelo/);
  });
});
