import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';

const api = vi.hoisted(() => ({ createPairingCode: vi.fn() }));
vi.mock('@/services/dataloggersApi', async () => {
  const actual = await vi.importActual<typeof import('@/services/dataloggersApi')>('@/services/dataloggersApi');
  return { ...actual, ...api };
});
vi.mock('@/config/environment', () => ({
  getConfig: () => ({ api: { baseUrl: 'https://platform.example' } }),
}));
// The key and its parameters, so the tests see which line was chosen and with what.
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k} ${JSON.stringify(o)}` : k),
  }),
}));

import { PairingCodeModal } from '../PairingCodeModal';
import type { Datalogger } from '@/services/dataloggersApi';

const CODE = 'NKZ-AAAA-BBBB-CCCC-DDDD';
const NOW = new Date('2026-12-10T10:00:00Z');
const inMinutes = (m: number) => new Date(NOW.getTime() + m * 60_000).toISOString();
const SENSORS = { id: 'dl-1', name: 'Field A', kind: 'datak', username: 'dl_a', status: 'active',
  devices: [{ externalId: 'probe_1', deviceUrn: 'urn:ngsi-ld:Device:tenant-a:probe_1' }] } as Datalogger;
const EMPTY = { ...SENSORS, id: 'dl-2', name: 'Orchard', devices: [] } as Datalogger;

const pairing = (over: Record<string, unknown> = {}) => ({
  code: CODE, expiresAt: inMinutes(10), issueMqttPassword: false, defaultIssueMqttPassword: false, ...over,
});
const apiError = (status: number, data: Record<string, unknown>) => Object.assign(new Error('x'), { response: { status, data } });
const checkbox = () => screen.getByRole('checkbox');
// Clicks «Create code» and lets the mocked request settle (fake timers rule out waitFor).
const create = async (name = 'dataloggers.link.pair.create') => {
  fireEvent.click(screen.getByRole('button', { name }));
  await act(async () => {});
};

beforeEach(() => {
  api.createPairingCode.mockReset();
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
  vi.setSystemTime(NOW);
});
afterEach(() => vi.useRealTimers());

describe('PairingCodeModal', () => {
  it('the close button waits while the code is being created (M10)', async () => {
    let resolve: (p: ReturnType<typeof pairing>) => void = () => undefined;
    api.createPairingCode.mockReturnValue(new Promise((r) => { resolve = r; }));
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.pair.create' }));
    expect(screen.getByRole('button', { name: 'close' })).toBeDisabled();
    await act(async () => { resolve(pairing()); });
    expect(screen.getByRole('button', { name: 'close' })).not.toBeDisabled();
  });

  it('defaults to keeping the password when the logger has sensors', async () => {
    api.createPairingCode.mockResolvedValue(pairing());
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    expect(checkbox()).not.toBeChecked();
    expect(api.createPairingCode).not.toHaveBeenCalled();
    await create();
    expect(api.createPairingCode).toHaveBeenCalledWith('dl-1', false);
  });

  it('defaults to issuing a password for a logger without sensors', async () => {
    api.createPairingCode.mockResolvedValue(pairing({ issueMqttPassword: true }));
    render(<PairingCodeModal datalogger={EMPTY} onClose={vi.fn()} />);
    expect(checkbox()).toBeChecked();
    await create();
    expect(api.createPairingCode).toHaveBeenCalledWith('dl-2', true);
  });

  it('warns about the cut before creating a code with a new password on a publishing logger', () => {
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    expect(screen.queryByText('dataloggers.link.pair.cut_warning')).toBeNull();
    fireEvent.click(checkbox());
    expect(screen.getByText('dataloggers.link.pair.cut_warning')).toBeInTheDocument();
    expect(api.createPairingCode).not.toHaveBeenCalled();
  });

  it('does not warn about a cut for a logger without sensors', () => {
    render(<PairingCodeModal datalogger={EMPTY} onClose={vi.fn()} />);
    expect(checkbox()).toBeChecked();
    expect(screen.queryByText('dataloggers.link.pair.cut_warning')).toBeNull();
  });

  it('shows the code, the platform address and the expiry once', async () => {
    api.createPairingCode.mockResolvedValue(pairing());
    const { unmount } = render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText(CODE)).toBeInTheDocument();
    expect(screen.getByText('https://platform.example')).toBeInTheDocument();
    expect(screen.getByText('dataloggers.link.pair.expires_in {"time":"10:00"}')).toBeInTheDocument();
    expect(screen.queryByText('dataloggers.link.pair.password_forced')).toBeNull();
    unmount();
    expect(document.body.innerHTML).not.toContain(CODE);
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    expect(document.body.innerHTML).not.toContain(CODE);
    expect(api.createPairingCode).toHaveBeenCalledTimes(1);
  });

  it('counts down and updates the remaining time', async () => {
    api.createPairingCode.mockResolvedValue(pairing());
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText(CODE)).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(65_000); });
    expect(screen.getByText('dataloggers.link.pair.expires_in {"time":"8:55"}')).toBeInTheDocument();
  });

  it('copies the code to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    api.createPairingCode.mockResolvedValue(pairing());
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText(CODE)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.pair.copy' }));
    expect(writeText).toHaveBeenCalledWith(CODE);
  });

  it('says so when the platform issued a password that was not asked for', async () => {
    api.createPairingCode.mockResolvedValue(pairing({ issueMqttPassword: true }));
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText(CODE)).toBeInTheDocument();
    expect(screen.getByText('dataloggers.link.pair.password_forced')).toBeInTheDocument();
  });

  it('removes the code when the countdown reaches zero and offers a new one', async () => {
    api.createPairingCode.mockResolvedValue(pairing({ expiresAt: inMinutes(1) }));
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText(CODE)).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(60_000); });
    expect(screen.queryByText(CODE)).toBeNull();
    expect(document.body.innerHTML).not.toContain(CODE);
    expect(screen.getByText('dataloggers.link.pair.expired')).toBeInTheDocument();
    api.createPairingCode.mockResolvedValue(pairing({ code: 'NKZ-EEEE-FFFF-GGGG-HHHH' }));
    await create('dataloggers.link.pair.create_new');
    expect(screen.getByText('NKZ-EEEE-FFFF-GGGG-HHHH')).toBeInTheDocument();
    expect(screen.queryByText('dataloggers.link.pair.expired')).toBeNull();
  });

  it('shows the server message when the request fails', async () => {
    api.createPairingCode.mockRejectedValue(apiError(502, { error: 'Database error', step: 'db' }));
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText('dataloggers.link.pair.error.generic (Database error (db))')).toBeInTheDocument();
    expect(screen.queryByText(CODE)).toBeNull();
    // The form stays, so the installer can try again.
    expect(screen.getByRole('button', { name: 'dataloggers.link.pair.create' })).toBeEnabled();
  });

  it.each([
    [409, { error: 'Datalogger is revoked' }, 'dataloggers.link.pair.error.revoked'],
    [409, { error: 'Tenant is suspended', step: 'tenant_suspended' }, 'dataloggers.link.pair.error.suspended'],
    [403, { error: 'TenantAdmin, PlatformAdmin or TechnicalConsultant required' }, 'dataloggers.link.pair.error.forbidden'],
    [404, { error: 'Datalogger not found' }, 'dataloggers.link.pair.error.not_found'],
  ])('maps %s %j to %s', async (status, body, key) => {
    api.createPairingCode.mockRejectedValue(apiError(status, body));
    render(<PairingCodeModal datalogger={SENSORS} onClose={vi.fn()} />);
    await create();
    expect(screen.getByText(key)).toBeInTheDocument();
  });

  it('calls onClose from the close button', () => {
    const onClose = vi.fn();
    render(<PairingCodeModal datalogger={SENSORS} onClose={onClose} />);
    fireEvent.click(screen.getByRole('button', { name: 'close' }));
    expect(onClose).toHaveBeenCalled();
  });
});
