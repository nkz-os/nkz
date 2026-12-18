import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ParcelAgroStatusDetail } from '../ParcelAgroStatusDetail';

const getParcelAgroStatus = vi.fn();
vi.mock('@/services/api', () => ({ default: { getParcelAgroStatus: (...a: unknown[]) => getParcelAgroStatus(...a) } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn() } }));

describe('ParcelAgroStatusDetail', () => {
  it('shows a neutral message, never the body of a failed response', async () => {
    const detail = "Failed to connect to upstream: HTTPConnectionPool(host='internal-svc', port=8000)";
    getParcelAgroStatus.mockRejectedValue({ message: 'Request failed with status code 502', response: { data: { error: detail } } });
    render(<ParcelAgroStatusDetail parcelId="urn:ngsi-ld:AgriParcel:demo-coop:p1" />);
    expect(await screen.findByText('parcelAgroStatus.load_error')).toBeInTheDocument();
    expect(screen.queryByText(/internal-svc|HTTPConnectionPool|status code 502/)).not.toBeInTheDocument();
  });
});
