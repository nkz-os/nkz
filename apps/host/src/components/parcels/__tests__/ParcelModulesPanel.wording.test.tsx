/**
 * The panel says what it is for, and says the state of each service once: the switch
 * for who may change it, plain text for who may not.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ParcelModulesPanel } from '../ParcelModulesPanel';
import { parcelApi, type ParcelModuleActivation } from '@/services/parcelApi';

vi.mock('@/services/parcelApi', () => ({
  parcelApi: { getParcelModules: vi.fn(), activateParcelModule: vi.fn(), deactivateParcelModule: vi.fn() },
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key, language: 'en' }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ error: vi.fn(), success: vi.fn() }) }));
let admin = true;
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: () => admin }) }));
vi.mock('@/context/ModuleContext', () => ({
  useModules: () => ({
    modules: [{
      id: 'soil', name: 'soil', displayName: 'Soil', label: 'Soil', version: '1.0.0', routePath: '/soil',
      metadata: { setup_parcel_url: 'http://soil.test/internal/setup-parcel' },
    }],
  }),
}));

const PARCEL = 'urn:ngsi-ld:AgriParcel:tenant-a:p1';
const rows = (enabled: boolean, setup_status: 'ok' | 'pending' | 'error' = 'ok') =>
  [{ module_id: 'soil', enabled, setup_status, last_error: null, updated_at: null } as ParcelModuleActivation];

describe('ParcelModulesPanel wording', () => {
  beforeEach(() => { admin = true; vi.mocked(parcelApi.getParcelModules).mockReset(); });

  it('explains what the services of a parcel are', async () => {
    vi.mocked(parcelApi.getParcelModules).mockResolvedValue([]);
    render(<ParcelModulesPanel parcelId={PARCEL} />);
    expect(screen.getByText('parcelModules.hint')).toBeInTheDocument();
    await screen.findByRole('switch');
  });

  it('puts the collapse button inside the heading, with no heading inside a button', async () => {
    vi.mocked(parcelApi.getParcelModules).mockResolvedValue([]);
    const { container } = render(<ParcelModulesPanel parcelId={PARCEL} />);
    await screen.findByRole('switch');
    const heading = screen.getByRole('heading', { name: 'parcelModules.title' });
    expect(heading.querySelector('button[aria-expanded="true"]')).not.toBeNull();
    expect(container.querySelector('button h1, button h2, button h3, button h4, button h5, button h6')).toBeNull();
  });

  it('says an active service once to who can change it: the switch, no badge', async () => {
    vi.mocked(parcelApi.getParcelModules).mockResolvedValue(rows(true));
    render(<ParcelModulesPanel parcelId={PARCEL} />);
    expect(await screen.findByRole('switch')).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByText('parcelModules.statusOk')).not.toBeInTheDocument();
  });

  it('keeps the badge for what the switch cannot say', async () => {
    vi.mocked(parcelApi.getParcelModules).mockResolvedValue(rows(true, 'pending'));
    render(<ParcelModulesPanel parcelId={PARCEL} />);
    expect(await screen.findByText('parcelModules.statusPending')).toBeInTheDocument();
  });

  it('shows the state as text, without a switch, to who cannot change it', async () => {
    admin = false;
    vi.mocked(parcelApi.getParcelModules).mockResolvedValue(rows(true));
    const { unmount } = render(<ParcelModulesPanel parcelId={PARCEL} />);
    expect(await screen.findByText('parcelModules.statusOk')).toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    unmount();

    vi.mocked(parcelApi.getParcelModules).mockResolvedValue([]);
    render(<ParcelModulesPanel parcelId={PARCEL} />);
    expect(await screen.findByText('inactive')).toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
  });
});
