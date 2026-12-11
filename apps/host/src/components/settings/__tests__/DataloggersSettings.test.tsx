import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const api = vi.hoisted(() => ({
  listDataloggers: vi.fn(),
  rotateDatalogger: vi.fn(),
  getDataloggerConfig: vi.fn(),
  revokeDatalogger: vi.fn(),
  enableDatalogger: vi.fn(),
  deleteDatalogger: vi.fn(),
  getLinkStatus: vi.fn(),
  placeSensor: vi.fn(),
  changeSensorOutputs: vi.fn(),
  activateLink: vi.fn(),
  unpairDatalogger: vi.fn(),
  createPairingCode: vi.fn(),
}));
const confirm = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }));

vi.mock('@/services/dataloggersApi', async () => {
  const actual = await vi.importActual<typeof import('@/services/dataloggersApi')>('@/services/dataloggersApi');
  return { ...actual, ...api };
});
vi.mock('@/context/ConfirmContext', () => ({ useConfirm: () => confirm }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => toast }));
const auth = vi.hoisted(() => ({ roles: ['TenantAdmin'] as string[] }));
vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({ hasAnyRole: (r: string[]) => r.some(x => auth.roles.includes(x)) }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k }) }));
vi.mock('@/components/EntityWizard/ParentEntitySelector', () => ({
  ParentEntitySelector: ({ onSelectMany }: { onSelectMany: (p: unknown[]) => void }) => (
    <button onClick={() => onSelectMany([{ id: 'urn:ngsi-ld:AgriParcel:acme:p1', type: 'AgriParcel', name: 'P1', geometry: null }])}>
      pick-parcel
    </button>
  ),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));

import { DataloggersSettings } from '../DataloggersSettings';

const NEVER_PAIRED = {
  paired: false, assignedUnavailable: false, routingState: null, routingStale: false, lastSeenAt: null,
  software: null, declaration: { receivedAt: null, error: null },
  routing: { version: null, appliedVersion: null, appliedResult: null, appliedAt: null, report: null },
  parameters: [], sensors: [],
};

const EMPTY = { id: 'dl-1', name: 'Field A', kind: 'datak', username: 'dl_a', status: 'active', devices: [] };
const BUSY = { id: 'dl-2', name: 'Orchard', kind: 'generic_mqtt', username: 'dl_b', status: 'revoked', devices: [{ externalId: 'probe_1', deviceUrn: 'urn:ngsi-ld:Device:tenant-a:probe_1' }] };

beforeEach(() => {
  Object.values(api).forEach(m => m.mockReset());
  confirm.mockReset().mockResolvedValue(true);
  auth.roles = ['TenantAdmin'];
  api.listDataloggers.mockResolvedValue([EMPTY, BUSY]);
  api.getLinkStatus.mockResolvedValue(NEVER_PAIRED);
});

describe('DataloggersSettings', () => {
  it('lists name, kind, status and device names', async () => {
    render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-2');
    expect(row).toHaveTextContent('Orchard');
    expect(row).toHaveTextContent('dataloggers.kind.generic_mqtt');
    expect(row).toHaveTextContent('dataloggers.status.revoked');
    expect(row).toHaveTextContent('probe_1');
  });

  it('delete disabled while devices remain', async () => {
    render(<DataloggersSettings />);
    const busy = await screen.findByTestId('datalogger-dl-2');
    const empty = await screen.findByTestId('datalogger-dl-1');
    expect(busy.querySelector('button[disabled]')).toHaveTextContent('dataloggers.delete.action');
    expect(empty.querySelector('button[disabled]')).toBeNull();
  });

  it('deleting an empty datalogger calls the API and reloads', async () => {
    api.deleteDatalogger.mockResolvedValue(undefined);
    render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-1');
    fireEvent.click(Array.from(row.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.delete.action')!);
    await waitFor(() => expect(api.deleteDatalogger).toHaveBeenCalledWith('dl-1'));
    await waitFor(() => expect(api.listDataloggers).toHaveBeenCalledTimes(2));
  });

  it('rotate shows the new password in a one-time modal and drops it on close', async () => {
    api.rotateDatalogger.mockResolvedValue({ password: 'pw-new' });
    api.getDataloggerConfig.mockResolvedValue({ mqtt: { host: 'broker.example', port: 8883, username: 'dl_a', password: null } });
    const { container } = render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-1');
    fireEvent.click(Array.from(row.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.rotate.action')!);
    expect(await screen.findByLabelText('dataloggers.credentials.password')).toHaveValue('pw-new');
    expect(screen.getByLabelText('dataloggers.credentials.host')).toHaveValue('broker.example');

    fireEvent.click(screen.getByText('dataloggers.credentials.saved'));
    await waitFor(() => expect(screen.queryByLabelText('dataloggers.credentials.password')).toBeNull());
    expect(container.innerHTML).not.toContain('pw-new');
    expect(document.body.innerHTML).not.toContain('pw-new');
  });

  it('still shows the new password when /config fails after the rotation', async () => {
    api.rotateDatalogger.mockResolvedValue({ password: 'pw-new' });
    api.getDataloggerConfig.mockRejectedValue(new Error('502'));
    render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-1');
    fireEvent.click(Array.from(row.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.rotate.action')!);
    expect(await screen.findByLabelText('dataloggers.credentials.password')).toHaveValue('pw-new');
    expect(screen.getByLabelText('dataloggers.credentials.username')).toHaveValue('dl_a');
    expect(screen.getByText('dataloggers.rotate.config_failed')).toBeInTheDocument();
    expect(screen.queryByLabelText('dataloggers.credentials.host')).toBeNull();
  });

  it('does not rotate when the confirmation is declined', async () => {
    confirm.mockResolvedValue(false);
    render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-1');
    fireEvent.click(Array.from(row.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.rotate.action')!);
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(api.rotateDatalogger).not.toHaveBeenCalled();
  });

  it('revoke and enable follow the status', async () => {
    api.revokeDatalogger.mockResolvedValue(undefined);
    api.enableDatalogger.mockResolvedValue(undefined);
    render(<DataloggersSettings />);
    const active = await screen.findByTestId('datalogger-dl-1');
    fireEvent.click(Array.from(active.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.revoke')!);
    await waitFor(() => expect(api.revokeDatalogger).toHaveBeenCalledWith('dl-1'));
    const revoked = await screen.findByTestId('datalogger-dl-2');
    fireEvent.click(Array.from(revoked.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.enable')!);
    await waitFor(() => expect(api.enableDatalogger).toHaveBeenCalledWith('dl-2'));
  });

  it('offers Pair only for DaTaK loggers and installers', async () => {
    const { unmount } = render(<DataloggersSettings />);
    const datak = await screen.findByTestId('datalogger-dl-1');
    const generic = await screen.findByTestId('datalogger-dl-2');
    const labels = (row: HTMLElement) => Array.from(row.querySelectorAll('button')).map(b => b.textContent);
    expect(labels(datak)).toContain('dataloggers.link.pair.action');
    expect(labels(generic)).not.toContain('dataloggers.link.pair.action');
    unmount();

    auth.roles = ['Farmer'];
    render(<DataloggersSettings />);
    const farmerRow = await screen.findByTestId('datalogger-dl-1');
    expect(labels(farmerRow)).not.toContain('dataloggers.link.pair.action');
  });

  it('opens the pairing dialog for the row and closes it', async () => {
    render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-1');
    fireEvent.click(Array.from(row.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.link.pair.action')!);
    expect(await screen.findByRole('dialog')).toHaveAccessibleName('dataloggers.link.pair.title');
    fireEvent.click(screen.getByRole('button', { name: 'close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('fetches and renders the link only for installers, and only for DaTaK loggers', async () => {
    api.getLinkStatus.mockResolvedValue({ ...NEVER_PAIRED, paired: true, routingState: 'declared_only' });
    const { unmount } = render(<DataloggersSettings />);
    expect(await screen.findByTestId('link-panel-dl-1')).toBeInTheDocument();
    expect(api.getLinkStatus).toHaveBeenCalledWith('dl-1');
    expect(api.getLinkStatus).not.toHaveBeenCalledWith('dl-2');
    expect(screen.queryByTestId('link-panel-dl-2')).toBeNull();
    unmount();

    api.getLinkStatus.mockClear();
    auth.roles = ['Farmer'];
    render(<DataloggersSettings />);
    await screen.findByTestId('datalogger-dl-1');
    await new Promise(r => setTimeout(r, 20));
    expect(api.getLinkStatus).not.toHaveBeenCalled();
    expect(screen.queryByTestId('link-panel-dl-1')).toBeNull();
  });

  it('places a sensor from the panel: the dialog gets the status parameters, and a save reads the status again', async () => {
    const WS = 'uid-ws';
    const pending = {
      sensorUid: 'uid-s', name: 'Wind station', description: null, state: 'pending', declared: true, active: true,
      readOnly: false, resumedAt: null, externalId: null, deviceUrn: null, deviceUpdatePending: false,
      windowSeconds: null, outputsEditable: false,
      outputs: [{
        outputUid: WS, name: 'windSpeed', unit: 'm/s', valueType: 'Number', declared: true, duplicateName: false,
        proposal: { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] }, problem: null, assigned: null, assignedProblem: null,
      }],
    };
    const status = {
      ...NEVER_PAIRED, paired: true, routingState: 'platform',
      routing: { version: 1, appliedVersion: 1, appliedResult: 'applied', appliedAt: null, report: null },
      parameters: [{ sdmAttribute: 'windSpeed', unitCode: 'MTS', defaultMedium: 'ambientAir' }], sensors: [pending],
    };
    api.getLinkStatus.mockResolvedValue(status);
    api.placeSensor.mockResolvedValue({ entity_id: 'urn:ngsi-ld:Device:tenant-a:x', externalId: 'x' });
    render(<DataloggersSettings />);
    const sensorRow = await screen.findByTestId('link-sensor-uid-s');
    fireEvent.click(Array.from(sensorRow.querySelectorAll('button')).find(b => b.textContent === 'dataloggers.link.place.action')!);
    const dialog = await screen.findByRole('dialog', { name: 'dataloggers.link.place.title' });
    // The status offered a parameter, so the dialog has something to assign.
    expect(dialog.querySelector('[data-testid="place-no-parameters"]')).toBeNull();
    expect(dialog.querySelector(`[data-testid="param-${WS}"]`)).not.toBeNull();
    fireEvent.change(screen.getByLabelText('wizard.geometry.latitude'), { target: { value: '42.5' } });
    fireEvent.change(screen.getByLabelText('wizard.geometry.longitude'), { target: { value: '-1.6' } });
    fireEvent.click(screen.getByText('pick-parcel'));
    const reads = api.getLinkStatus.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.place.save' }));
    await waitFor(() => expect(api.placeSensor).toHaveBeenCalledWith('dl-1', 'uid-s', expect.objectContaining({
      outputs: [{ outputUid: WS, sdmAttribute: 'windSpeed', statistics: ['mean'] }],
    })));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(api.getLinkStatus.mock.calls.length).toBeGreaterThan(reads));
  });
});

describe('DataloggersSettings: sensor dialogs', () => {
  const WS = 'uid-ws';
  const sensorOf = (over: Record<string, unknown>) => ({
    sensorUid: 'uid-s', name: 'Wind station', description: null, state: 'pending', declared: true, active: true,
    readOnly: false, resumedAt: null, externalId: null, deviceUrn: null, deviceUpdatePending: false,
    windowSeconds: null, outputsEditable: false,
    outputs: [{
      outputUid: WS, name: 'windSpeed', unit: 'm/s', valueType: 'Number', declared: true, duplicateName: false,
      proposal: { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] }, problem: null, assigned: null, assignedProblem: null,
    }],
    ...over,
  });
  const statusOf = (sensors: unknown[]) => ({
    ...NEVER_PAIRED, paired: true, routingState: 'platform',
    routing: { version: 1, appliedVersion: 1, appliedResult: 'applied', appliedAt: null, report: null },
    parameters: [{ sdmAttribute: 'windSpeed', unitCode: 'MTS', defaultMedium: 'ambientAir' }], sensors,
  });
  const SECOND = { ...EMPTY, id: 'dl-3', name: 'Orchard 2' };
  const click = (root: HTMLElement, label: string) =>
    fireEvent.click(Array.from(root.querySelectorAll('button')).find((b) => b.textContent === label)!);

  it('changes the outputs of a placed sensor from the panel and reads the status again', async () => {
    const placed = sensorOf({
      state: 'connected', outputsEditable: true, windowSeconds: 300, externalId: 'probe-a-1',
      outputs: [{
        outputUid: WS, name: 'windSpeed', unit: 'm/s', valueType: 'Number', declared: true, duplicateName: false,
        proposal: null, problem: null, assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] }, assignedProblem: null,
      }],
    });
    api.getLinkStatus.mockResolvedValue(statusOf([placed]));
    api.changeSensorOutputs.mockResolvedValue({ entity_id: 'urn:ngsi-ld:Device:tenant-a:probe-a-1', externalId: 'probe-a-1', outputs: {} });
    render(<DataloggersSettings />);
    click(await screen.findByTestId('link-sensor-uid-s'), 'dataloggers.link.edit.action');
    const dialog = await screen.findByRole('dialog', { name: 'dataloggers.link.edit.title' });
    // The dialog got the parameters the status offered.
    expect(dialog.querySelector(`[data-testid="param-${WS}"]`)).not.toBeNull();
    expect(dialog.querySelector('[data-testid="place-no-parameters"]')).toBeNull();
    const reads = api.getLinkStatus.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.edit.save' }));
    await waitFor(() => expect(api.changeSensorOutputs).toHaveBeenCalledWith('dl-1', 'uid-s', {
      windowSeconds: 300, outputs: [{ outputUid: WS, sdmAttribute: 'windSpeed', statistics: ['mean'] }],
    }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(api.getLinkStatus.mock.calls.length).toBeGreaterThan(reads));
  });

  describe('the list is read again after the panel changed something (I1)', () => {
    const WITH_DEVICE = { ...EMPTY, devices: [{ externalId: 'probe-a-1', deviceUrn: 'urn:ngsi-ld:Device:tenant-a:probe-a-1' }] };
    const pairingDialog = async (row: HTMLElement) => {
      click(row, 'dataloggers.link.pair.action');
      return screen.findByRole('dialog', { name: 'dataloggers.link.pair.title' });
    };

    it('a placement reloads the list: the pairing dialog then warns about the cut and starts unticked', async () => {
      // First read: no device yet. Every later read: the placed sensor is a device of the logger.
      api.listDataloggers.mockReset().mockResolvedValueOnce([EMPTY]).mockResolvedValue([WITH_DEVICE]);
      api.getLinkStatus.mockResolvedValue(statusOf([sensorOf({})]));
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      click(await within(row).findByTestId('link-sensor-uid-s'), 'dataloggers.link.place.action');
      await screen.findByRole('dialog', { name: 'dataloggers.link.place.title' });
      fireEvent.change(screen.getByLabelText('wizard.geometry.latitude'), { target: { value: '42.5' } });
      fireEvent.change(screen.getByLabelText('wizard.geometry.longitude'), { target: { value: '-1.6' } });
      fireEvent.click(screen.getByText('pick-parcel'));
      fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.place.save' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      await waitFor(() => expect(api.listDataloggers).toHaveBeenCalledTimes(2));
      await waitFor(() => expect(within(row).getByText('dataloggers.device_count')).toBeInTheDocument());

      const dialog = await pairingDialog(row);
      const box = within(dialog).getByRole('checkbox');
      expect(box).not.toBeChecked();
      fireEvent.click(box);
      expect(within(dialog).getByText('dataloggers.link.pair.cut_warning')).toBeInTheDocument();
    });

    it('an unpair from the panel reloads the list', async () => {
      api.getLinkStatus.mockResolvedValue(statusOf([]));
      api.unpairDatalogger.mockResolvedValue(undefined);
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      await waitFor(() => expect(within(row).getByTestId('link-panel-dl-1')).toBeInTheDocument());
      const reads = api.listDataloggers.mock.calls.length;
      click(row, 'dataloggers.link.unpair.action');
      await waitFor(() => expect(api.unpairDatalogger).toHaveBeenCalledWith('dl-1'));
      await waitFor(() => expect(api.listDataloggers.mock.calls.length).toBeGreaterThan(reads));
    });

    it('a failed unpair does not reload the list', async () => {
      api.getLinkStatus.mockResolvedValue(statusOf([]));
      api.unpairDatalogger.mockRejectedValue({ response: { status: 500, data: {} } });
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      await waitFor(() => expect(within(row).getByTestId('link-panel-dl-1')).toBeInTheDocument());
      const reads = api.listDataloggers.mock.calls.length;
      click(row, 'dataloggers.link.unpair.action');
      await waitFor(() => expect(toast.error).toHaveBeenCalled());
      expect(api.listDataloggers.mock.calls.length).toBe(reads);
    });
  });

  it('recovers a placement answered 502 at the routing step: the stale line retries and clears', async () => {
    let stale = false;
    api.getLinkStatus.mockImplementation(async () => ({ ...statusOf([sensorOf({})]), routingStale: stale }));
    api.placeSensor.mockImplementation(async () => {
      stale = true;
      throw { response: { status: 502, data: { error: 'Routing could not be built', step: 'routing' } } };
    });
    api.activateLink.mockImplementation(async () => {
      stale = false;
      return {};
    });
    render(<DataloggersSettings />);
    const row = await screen.findByTestId('datalogger-dl-1');
    click(await within(row).findByTestId('link-sensor-uid-s'), 'dataloggers.link.place.action');
    await screen.findByRole('dialog', { name: 'dataloggers.link.place.title' });
    fireEvent.change(screen.getByLabelText('wizard.geometry.latitude'), { target: { value: '42.5' } });
    fireEvent.change(screen.getByLabelText('wizard.geometry.longitude'), { target: { value: '-1.6' } });
    fireEvent.click(screen.getByText('pick-parcel'));
    fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.place.save' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(api.placeSensor).toHaveBeenCalledTimes(1);
    expect(await within(row).findByText('dataloggers.link.routing.stale')).toBeInTheDocument();

    fireEvent.click(within(row).getByRole('button', { name: 'dataloggers.link.retry' }));
    await waitFor(() => expect(api.activateLink).toHaveBeenCalledWith('dl-1'));
    await waitFor(() => expect(within(row).queryByText('dataloggers.link.routing.stale')).toBeNull());
    // The placement itself is never repeated.
    expect(api.placeSensor).toHaveBeenCalledTimes(1);
  });

  describe('the MQTT renewal notice (R48)', () => {
    const place = async (row: HTMLElement) => {
      click(await within(row).findByTestId('link-sensor-uid-s'), 'dataloggers.link.place.action');
      await screen.findByRole('dialog', { name: 'dataloggers.link.place.title' });
      fireEvent.change(screen.getByLabelText('wizard.geometry.latitude'), { target: { value: '42.5' } });
      fireEvent.change(screen.getByLabelText('wizard.geometry.longitude'), { target: { value: '-1.6' } });
      fireEvent.click(screen.getByText('pick-parcel'));
      fireEvent.click(screen.getByRole('button', { name: 'dataloggers.link.place.save' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    };
    const NOTICE = 'dataloggers.link.place.needs_rotation';
    beforeEach(() => {
      api.listDataloggers.mockResolvedValue([EMPTY, SECOND]);
      api.getLinkStatus.mockImplementation(async (id: string) => (id === 'dl-1' ? statusOf([sensorOf({})]) : NEVER_PAIRED));
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x', needs_rotation: true });
    });

    it('stays in the row of that datalogger until dismissed, beyond the toast', async () => {
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      expect(within(row).queryByText(NOTICE)).toBeNull();
      await place(row);
      expect(toast.warning).toHaveBeenCalledWith(NOTICE, expect.any(Number));
      expect(within(row).getByText(NOTICE)).toBeInTheDocument();
      expect(within(screen.getByTestId('datalogger-dl-3')).queryByText(NOTICE)).toBeNull();
      fireEvent.click(within(row).getByTestId('needs-rotation-dismiss-dl-1'));
      expect(within(row).queryByText(NOTICE)).toBeNull();
    });

    it('is cleared when the pairing dialog opens for that datalogger', async () => {
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      await place(row);
      expect(within(row).getByText(NOTICE)).toBeInTheDocument();
      click(row, 'dataloggers.link.pair.action');
      await screen.findByRole('dialog', { name: 'dataloggers.link.pair.title' });
      expect(within(row).queryByText(NOTICE)).toBeNull();
    });

    it('opening the pairing dialog of another datalogger keeps it', async () => {
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      await place(row);
      click(screen.getByTestId('datalogger-dl-3'), 'dataloggers.link.pair.action');
      await screen.findByRole('dialog', { name: 'dataloggers.link.pair.title' });
      expect(within(row).getByText(NOTICE)).toBeInTheDocument();
    });

    it('a placement without the flag shows no notice', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      render(<DataloggersSettings />);
      const row = await screen.findByTestId('datalogger-dl-1');
      await place(row);
      expect(within(row).queryByText(NOTICE)).toBeNull();
    });
  });
});
