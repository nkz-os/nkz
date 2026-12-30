/**
 * The panel shows the services of the parcel on screen: an answer that belongs to
 * another parcel, however late it arrives, never replaces them.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ParcelModulesPanel } from '../ParcelModulesPanel';
import { parcelApi, type ParcelModuleActivation } from '@/services/parcelApi';

vi.mock('@/services/parcelApi', () => ({
  parcelApi: {
    getParcelModules: vi.fn(),
    activateParcelModule: vi.fn(),
    deactivateParcelModule: vi.fn(),
  },
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key, language: 'en' }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ error: vi.fn(), success: vi.fn() }) }));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: () => true }) }));
vi.mock('@/context/ModuleContext', () => ({
  useModules: () => ({
    modules: [{
      id: 'soil', name: 'soil', displayName: 'Soil', label: 'Soil', version: '1.0.0', routePath: '/soil',
      metadata: { setup_parcel_url: 'http://soil.test/internal/setup-parcel' },
    }],
  }),
}));

const FIRST = 'urn:ngsi-ld:AgriParcel:tenant-a:first';
const SECOND = 'urn:ngsi-ld:AgriParcel:tenant-a:second';
const row = (enabled: boolean): ParcelModuleActivation =>
  ({ module_id: 'soil', enabled, setup_status: 'ok', last_error: null, updated_at: null }) as ParcelModuleActivation;

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

describe('ParcelModulesPanel on a change of parcel', () => {
  beforeEach(() => {
    vi.mocked(parcelApi.getParcelModules).mockReset();
    vi.mocked(parcelApi.deactivateParcelModule).mockReset();
  });

  it('drops the answer of the previous parcel when it arrives after the new one', async () => {
    const first = deferred<ParcelModuleActivation[]>();
    vi.mocked(parcelApi.getParcelModules).mockImplementation((id: string) =>
      id === FIRST ? first.promise : Promise.resolve([row(true)]));

    const { rerender } = render(<ParcelModulesPanel parcelId={FIRST} />);
    rerender(<ParcelModulesPanel parcelId={SECOND} />);
    expect(await screen.findByRole('switch')).toHaveAttribute('aria-checked', 'true');

    await act(async () => { first.resolve([row(false)]); });

    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'true');
  });

  it('keeps the new parcel as it is when a change asked on the previous one ends', async () => {
    const change = deferred<{ setup_status: 'ok' }>();
    vi.mocked(parcelApi.deactivateParcelModule).mockReturnValue(change.promise as never);
    // The first parcel reads as switched off once its change is done.
    let firstReads = 0;
    vi.mocked(parcelApi.getParcelModules).mockImplementation(async (id: string) =>
      id === FIRST ? [row(firstReads++ === 0)] : [row(true)]);

    const { rerender } = render(<ParcelModulesPanel parcelId={FIRST} />);
    fireEvent.click(await screen.findByRole('switch'));
    await waitFor(() => expect(parcelApi.deactivateParcelModule).toHaveBeenCalledWith(FIRST, 'soil'));

    rerender(<ParcelModulesPanel parcelId={SECOND} />);
    expect(await screen.findByRole('switch')).toHaveAttribute('aria-checked', 'true');

    await act(async () => { change.resolve({ setup_status: 'ok' }); });

    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'true');
    expect(vi.mocked(parcelApi.getParcelModules).mock.calls.map(([id]) => id)).toEqual([FIRST, SECOND]);
  });

  it('shows no switch of the previous parcel while the new one loads or when its load fails', async () => {
    const second = deferred<ParcelModuleActivation[]>();
    let fail!: (reason: Error) => void;
    const third = new Promise<ParcelModuleActivation[]>((_, reject) => { fail = reject; });
    vi.mocked(parcelApi.getParcelModules).mockImplementation((id: string) =>
      id === FIRST ? Promise.resolve([row(true)]) : id === SECOND ? second.promise : third);

    const { rerender } = render(<ParcelModulesPanel parcelId={FIRST} />);
    expect(await screen.findByRole('switch')).toHaveAttribute('aria-checked', 'true');

    rerender(<ParcelModulesPanel parcelId={SECOND} />);
    expect(screen.queryByRole('switch')).toBeNull();
    expect(screen.getByText('parcelModules.loading')).toBeInTheDocument();

    rerender(<ParcelModulesPanel parcelId="urn:ngsi-ld:AgriParcel:tenant-a:third" />);
    await act(async () => { fail(new Error('load failed')); });
    expect(screen.queryByRole('switch')).toBeNull();
    expect(screen.getByText('parcelModules.loadError')).toBeInTheDocument();
  });

  it('sends a change with the parcel on screen', async () => {
    vi.mocked(parcelApi.deactivateParcelModule).mockResolvedValue({ setup_status: 'ok' } as never);
    vi.mocked(parcelApi.getParcelModules).mockResolvedValue([row(true)]);

    const { rerender } = render(<ParcelModulesPanel parcelId={FIRST} />);
    await screen.findByRole('switch');
    rerender(<ParcelModulesPanel parcelId={SECOND} />);
    fireEvent.click(await screen.findByRole('switch'));

    await waitFor(() => expect(parcelApi.deactivateParcelModule).toHaveBeenCalledTimes(1));
    expect(parcelApi.deactivateParcelModule).toHaveBeenCalledWith(SECOND, 'soil');
  });
});
