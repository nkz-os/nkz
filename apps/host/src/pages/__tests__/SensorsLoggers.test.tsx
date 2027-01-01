/** The Sensors page says which datalogger and parcel each sensor belongs to, and lets the person sort and narrow. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';

const { listSensors, listParcels, listDataloggers, roles, deleteSDMEntity } = vi.hoisted(() => ({
  deleteSDMEntity: vi.fn(),
  listSensors: vi.fn(), listParcels: vi.fn(), listDataloggers: vi.fn(), roles: { installer: true },
}));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() } }));
vi.mock('@/services/api', () => ({ default: { listSensors, deleteSDMEntity } }));
vi.mock('@/services/parcelApi', () => ({ parcelApi: { listParcelNames: listParcels } }));
vi.mock('@/services/dataloggersApi', () => ({
  DATALOGGER_INSTALLER_ROLES: ['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant'],
  listDataloggers,
}));
vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
}));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (k: string, o?: { count?: number }) => (o?.count === undefined ? k : `${k}:${o.count}`), language: 'en' }),
}));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: () => roles.installer }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ success: vi.fn(), error: vi.fn() }) }));
vi.mock('@/hooks/useEntityDependencies', () => ({
  useEntityDependencies: () => ({ checkDependenciesBatch: vi.fn().mockResolvedValue([]), shouldBlockDeletion: () => false, isChecking: false }),
}));
vi.mock('@/components/EntityWizard', () => ({ EntityWizard: () => null }));
vi.mock('@/components/AssetManager/DeleteConfirmationModal', () => ({
  DeleteConfirmationModal: ({ isOpen, onConfirm }: { isOpen: boolean; onConfirm: () => void }) =>
    (isOpen ? <button type="button" onClick={onConfirm}>confirm-delete</button> : null),
}));

import { Sensors } from '../Sensors';

const urn = (id: string) => `urn:ngsi-ld:Device:acme:${id}`;
const parcelUrn = 'urn:ngsi-ld:AgriParcel:acme:p1';
const device = (id: string, extra: Record<string, unknown> = {}) => ({
  id: urn(id), type: 'Device', name: { type: 'Property', value: `Probe ${id}` }, ...extra,
});
const sensorNames = () => screen.getAllByText(/^Probe /).map((cell) => cell.textContent);
const show = async () => { render(<Sensors />); await screen.findByText('Probe a'); };

beforeEach(() => {
  [listSensors, listParcels, listDataloggers].forEach((f) => f.mockReset());
  roles.installer = true;
  listSensors.mockResolvedValue([
    device('a', { controlledAsset: { type: 'Relationship', object: [parcelUrn] }, dateInstalled: { type: 'Property', value: '2026-12-20T00:00:00Z' } }),
    device('b'),
    device('c'),
  ]);
  listParcels.mockResolvedValue(new Map([[parcelUrn, 'Upper field']]));
  listDataloggers.mockResolvedValue([
    { id: 'l1', name: 'North mast', kind: 'datak', status: 'active', username: 'mqtt-user-1', created_at: '2026-12-01T00:00:00Z', devices: [{ externalId: 'a', deviceUrn: urn('a') }], gateway: null },
    { id: 'l2', name: 'Barn', kind: 'generic_mqtt', status: 'revoked', username: 'mqtt-user-2', created_at: null, devices: [{ externalId: 'b', deviceUrn: urn('b') }], gateway: null },
  ]);
});

describe('Sensors page: dataloggers and parcels', () => {
  it('shows the datalogger and the parcel of each sensor, and says when a sensor has none', async () => {
    await show();
    const row = screen.getByText('Probe a').closest('tr')!;
    expect(within(row).getAllByText('North mast').length).toBeGreaterThan(0);
    expect(within(row).getAllByText('Upper field').length).toBeGreaterThan(0);
    const orphan = screen.getByText('Probe c').closest('tr')!;
    expect(within(orphan).getAllByText('sensors.no_datalogger').length).toBeGreaterThan(0);
  });

  it('sorts by datalogger first, and by another column when its heading is pressed', async () => {
    await show();
    expect(sensorNames()).toEqual(['Probe b', 'Probe a', 'Probe c']);
    fireEvent.click(screen.getByRole('button', { name: 'sensors.device' }));
    expect(sensorNames()).toEqual(['Probe a', 'Probe b', 'Probe c']);
    fireEvent.click(screen.getByRole('button', { name: 'sensors.device' }));
    expect(sensorNames()).toEqual(['Probe c', 'Probe b', 'Probe a']);
    expect(screen.getByRole('columnheader', { name: 'sensors.device' })).toHaveAttribute('aria-sort', 'descending');
  });

  it('narrows the table to the sensors of the datalogger chosen, and back', async () => {
    await show();
    const strip = screen.getByRole('region', { name: 'sensors.loggers.title' });
    fireEvent.click(within(strip).getByRole('button', { name: /Barn/ }));
    expect(sensorNames()).toEqual(['Probe b']);
    fireEvent.click(within(strip).getByRole('button', { name: /Barn/ }));
    expect(sensorNames()).toHaveLength(3);
    fireEvent.click(within(strip).getByRole('button', { name: /sensors\.no_datalogger/ }));
    expect(sensorNames()).toEqual(['Probe c']);
  });

  it('says what each datalogger is, and never shows its account', async () => {
    await show();
    const strip = screen.getByRole('region', { name: 'sensors.loggers.title' });
    expect(within(strip).getByRole('button', { name: /North mast/ }).textContent).toContain('dataloggers.kind.datak');
    expect(within(strip).getByRole('button', { name: /North mast/ }).textContent).toContain('sensors.loggers.sensor_count:1');
    expect(within(strip).getByRole('button', { name: /Barn/ }).textContent).toContain('dataloggers.status.revoked');
    expect(document.body.textContent).not.toContain('mqtt-user');
  });

  it('offers the way to manage dataloggers only to those who may', async () => {
    await show();
    expect(screen.getByRole('link', { name: 'sensors.loggers.manage' })).toHaveAttribute('href', '/settings');
  });

  it('offers no way to manage dataloggers to the other roles', async () => {
    roles.installer = false;
    await show();
    expect(screen.queryByRole('link', { name: 'sensors.loggers.manage' })).toBeNull();
    expect(screen.getByRole('region', { name: 'sensors.loggers.title' })).toBeTruthy();
  });

  it('reads dataloggers and parcel names once on opening, again on refresh, and never on sorting, filtering or deleting', async () => {
    await show();
    expect([listDataloggers.mock.calls.length, listParcels.mock.calls.length]).toEqual([1, 1]);
    fireEvent.click(screen.getByRole('button', { name: 'sensors.device' }));
    fireEvent.click(within(screen.getByRole('region', { name: 'sensors.loggers.title' })).getByRole('button', { name: /Barn/ }));
    fireEvent.change(screen.getByPlaceholderText('common.search'), { target: { value: 'probe' } });
    deleteSDMEntity.mockResolvedValue({});
    fireEvent.click(screen.getAllByTitle('common.delete')[0]);
    fireEvent.click(await screen.findByText('confirm-delete'));
    await waitFor(() => expect(listSensors).toHaveBeenCalledTimes(2));
    expect([listDataloggers.mock.calls.length, listParcels.mock.calls.length]).toEqual([1, 1]);
    fireEvent.click(screen.getByRole('button', { name: /common\.refresh/ }));
    await waitFor(() => expect(listDataloggers).toHaveBeenCalledTimes(2));
    expect(listParcels).toHaveBeenCalledTimes(2);
  });

  it('starts folded on a phone, opens on request, and names the datalogger chosen when folded again', async () => {
    const matchMedia = vi.fn().mockReturnValue({ matches: false });
    vi.stubGlobal('matchMedia', matchMedia);
    try {
      await show();
      const strip = screen.getByRole('region', { name: 'sensors.loggers.title' });
      const fold = within(strip).getByRole('button', { name: /sensors\.loggers\.title/ });
      expect(fold).toHaveAttribute('aria-expanded', 'false');
      expect(within(strip).queryByRole('button', { name: /Barn/ })).toBeNull();
      fireEvent.click(fold);
      fireEvent.click(within(strip).getByRole('button', { name: /Barn/ }));
      fireEvent.click(fold);
      expect(fold.textContent).toContain('Barn');
      expect(sensorNames()).toEqual(['Probe b']);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('says the datalogger is not available when that read fails, and still lists the sensors', async () => {
    listDataloggers.mockRejectedValue(new Error('Request failed with status code 500'));
    await show();
    expect(sensorNames()).toHaveLength(3);
    const row = screen.getByText('Probe c').closest('tr')!;
    expect(within(row).getAllByText('sensors.unavailable').length).toBeGreaterThan(0);
    expect(within(row).queryByText('sensors.no_datalogger')).toBeNull();
    expect(screen.queryByRole('region', { name: 'sensors.loggers.title' })).toBeNull();
  });

  it('shows a dash, never the identifier, for a parcel whose name was not read', async () => {
    listParcels.mockRejectedValue(new Error('Request failed with status code 500'));
    await show();
    expect(document.body.textContent).not.toContain(parcelUrn);
    expect(screen.queryByText('Upper field')).toBeNull();
  });
});
