// The link panel offers «convert to own profile» on sensors that still use a shared profile.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { LinkSensor, LinkStatus } from '@/services/dataloggersApi';

const api = vi.hoisted(() => ({ getLinkStatus: vi.fn() }));
const adoptApi = vi.hoisted(() => ({ adoptSensor: vi.fn(), adoptAllSensors: vi.fn() }));
const confirm = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }));

vi.mock('@/services/dataloggersApi', async () => {
  const actual = await vi.importActual<typeof import('@/services/dataloggersApi')>('@/services/dataloggersApi');
  return { ...actual, ...api };
});
vi.mock('@/services/dataloggersAdoptApi', () => adoptApi);
vi.mock('@/context/ConfirmContext', () => ({ useConfirm: () => confirm }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => toast }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k} ${JSON.stringify(o)}` : k),
    i18n: { language: 'en' },
  }),
}));

import { DataloggerLinkPanel } from '../DataloggerLinkPanel';

const K = 'dataloggers.link.adopt';
const sensor = (uid: string, name: string, over: Partial<LinkSensor> = {}): LinkSensor => ({
  sensorUid: uid, name, description: null, state: 'connected', declared: true, active: true, readOnly: false,
  resumedAt: null, externalId: `probe-${uid}`, deviceUrn: `urn:ngsi-ld:Device:tenant-a:probe-${uid}`, deviceUpdatePending: false,
  windowSeconds: null, outputsEditable: false, outputs: [],
  ...over,
});
const status = (sensors: LinkSensor[], over: Partial<LinkStatus> = {}): LinkStatus => ({
  paired: true, assignedUnavailable: false, routingState: 'platform', routingStale: false, lastSeenAt: null, software: null,
  declaration: { receivedAt: null, error: null },
  routing: { version: 3, appliedVersion: 3, appliedResult: 'applied', appliedAt: null, report: { version: 3, hash: 'h3', result: 'applied', reason: null, details: [] } },
  sensors, parameters: [],
  ...over,
} as unknown as LinkStatus);

const OLD_A = sensor('a', 'Old probe A');
const OLD_B = sensor('b', 'Old probe B');
const PLACED = sensor('c', 'Placed probe', { outputsEditable: true, windowSeconds: 60 });

async function mount(st: LinkStatus) {
  api.getLinkStatus.mockResolvedValue(st);
  render(<DataloggerLinkPanel dataloggerId="logger-1" onPlace={() => {}} onEdit={() => {}} />);
  await screen.findByTestId('link-panel-logger-1');
}
const row = (uid: string) => within(screen.getByTestId(`link-sensor-${uid}`));
const refusal = (status: number, data: Record<string, unknown>) => ({ response: { status, data } });

beforeEach(() => {
  vi.clearAllMocks();
  confirm.mockResolvedValue(true);
});
afterEach(cleanup);

describe('where the button shows', () => {
  it('only on connected sensors that still use a shared profile', async () => {
    await mount(status([OLD_A, PLACED]));
    expect(row('a').getByRole('button', { name: `${K}.action` })).toBeTruthy();
    expect(row('c').queryByRole('button', { name: `${K}.action` })).toBeNull();
    // one such sensor: no «convert all»
    expect(screen.queryByRole('button', { name: `${K}.all.action` })).toBeNull();
  });

  it('adds «convert all» with two or more', async () => {
    await mount(status([OLD_A, OLD_B, PLACED]));
    expect(screen.getByRole('button', { name: `${K}.all.action` })).toBeTruthy();
  });

  it('not while the platform does not route the logger, nor when it is not paired', async () => {
    await mount(status([OLD_A, OLD_B], { routingState: 'declared_only' }));
    expect(screen.queryByRole('button', { name: `${K}.action` })).toBeNull();
    expect(screen.queryByRole('button', { name: `${K}.all.action` })).toBeNull();
    cleanup();
    await mount(status([OLD_A, OLD_B], { paired: false }));
    expect(screen.queryByRole('button', { name: `${K}.action` })).toBeNull();
  });
});

describe('converting one sensor', () => {
  it('asks first, naming the sensor, and does nothing when cancelled', async () => {
    confirm.mockResolvedValue(false);
    await mount(status([OLD_A]));
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toMatchObject({ message: `${K}.confirm {"name":"Old probe A"}`, tone: 'danger' });
    expect(adoptApi.adoptSensor).not.toHaveBeenCalled();
  });

  it('converts, says so and reads the status again', async () => {
    adoptApi.adoptSensor.mockResolvedValue({ sensorUid: 'a', result: 'adopted', entityId: 'x', routingUnchanged: true });
    await mount(status([OLD_A]));
    const reads = api.getLinkStatus.mock.calls.length;
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(`${K}.result.adopted`));
    expect(adoptApi.adoptSensor).toHaveBeenCalledWith('logger-1', 'a');
    await waitFor(() => expect(api.getLinkStatus.mock.calls.length).toBeGreaterThan(reads));
  });

  it('shows already_adopted as neutral and a pending routing rebuild as a warning', async () => {
    adoptApi.adoptSensor.mockResolvedValueOnce({ sensorUid: 'a', result: 'already_adopted', entityId: 'x' });
    await mount(status([OLD_A]));
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(`${K}.result.already_adopted`));
    adoptApi.adoptSensor.mockResolvedValueOnce({
      sensorUid: 'a', result: 'adopted', entityId: 'x', routingUnchanged: true, routingError: { status: 502, error: 'x', step: 'routing' },
    });
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(toast.warning).toHaveBeenCalledWith(`${K}.result.routing_later`));
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a refusal that changes nothing is explained and stays on the row', async () => {
    adoptApi.adoptSensor.mockRejectedValue(refusal(409, { error: 'adopt_would_change_routing' }));
    await mount(status([OLD_A]));
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.unchanged_routing`));
    expect(row('a').getByRole('alert').textContent).toBe(`${K}.error.unchanged_routing`);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('the reason leaves the row once the sensor has its own profile', async () => {
    adoptApi.adoptSensor.mockRejectedValue(refusal(409, { error: 'placement_in_progress' }));
    await mount(status([OLD_A]));
    // the read after the attempt finds the sensor already converted by the other operation
    api.getLinkStatus.mockResolvedValue(status([{ ...OLD_A, outputsEditable: true }]));
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.busy`));
    await waitFor(() => expect(row('a').queryByRole('button', { name: `${K}.action` })).toBeNull());
    expect(row('a').queryByRole('alert')).toBeNull();
  });

  it('another change in progress asks to try again shortly', async () => {
    adoptApi.adoptSensor.mockRejectedValue(refusal(409, { error: 'Device profile change in progress', step: 'device_profile' }));
    await mount(status([OLD_A]));
    fireEvent.click(row('a').getByRole('button', { name: `${K}.action` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.busy`));
  });
});

describe('a conversion left half done', () => {
  const HALF = sensor('h', 'Half converted', { outputsEditable: true, deviceUpdatePending: true, adoptPending: true, windowSeconds: 60 });
  const OUTPUTS_HALF = sensor('o', 'Outputs half sent', { outputsEditable: true, deviceUpdatePending: true, adoptPending: false, windowSeconds: 60 });

  it('offers to complete it, and neither retry nor changing its outputs', async () => {
    await mount(status([HALF]));
    expect(row('h').getByRole('button', { name: `${K}.complete` })).toBeTruthy();
    expect(row('h').queryByRole('button', { name: 'dataloggers.link.retry' })).toBeNull();
    expect(row('h').queryByRole('button', { name: 'dataloggers.link.edit.action' })).toBeNull();
    expect(row('h').queryByRole('button', { name: `${K}.action` })).toBeNull();
  });

  it('completes it with the same call, without asking again', async () => {
    adoptApi.adoptSensor.mockResolvedValue({ sensorUid: 'h', result: 'adopted', entityId: 'x', routingUnchanged: true });
    await mount(status([HALF]));
    fireEvent.click(row('h').getByRole('button', { name: `${K}.complete` }));
    await waitFor(() => expect(adoptApi.adoptSensor).toHaveBeenCalledWith('logger-1', 'h'));
    expect(confirm).not.toHaveBeenCalled();
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(`${K}.result.adopted`));
  });

  it('an outputs change half sent keeps retry and its edit button, as before', async () => {
    await mount(status([OUTPUTS_HALF]));
    expect(row('o').getByRole('button', { name: 'dataloggers.link.retry' })).toBeTruthy();
    expect(row('o').getByRole('button', { name: 'dataloggers.link.edit.action' })).toBeTruthy();
    expect(row('o').queryByRole('button', { name: `${K}.complete` })).toBeNull();
  });
});

describe('converting all', () => {
  it('asks with the number of sensors and reports what happened to each', async () => {
    adoptApi.adoptAllSensors.mockResolvedValue({
      dataloggerId: 'logger-1',
      sensors: [
        { sensorUid: 'a', result: 'adopted', entityId: 'x', routingUnchanged: true },
        { sensorUid: 'b', result: 'failed', status: 409, error: 'adopt_would_change_routing', step: null },
        { sensorUid: 'c', result: 'already_adopted', entityId: 'y' },
      ],
    });
    await mount(status([OLD_A, OLD_B, PLACED]));
    fireEvent.click(screen.getByRole('button', { name: `${K}.all.action` }));
    await waitFor(() => expect(toast.warning).toHaveBeenCalledWith(`${K}.all.partial {"adopted":1,"failed":1,"pending":0}`));
    expect(confirm.mock.calls[0][0]).toMatchObject({ message: `${K}.all.confirm {"total":2}`, tone: 'danger' });
    expect(row('b').getByRole('alert').textContent).toBe(`${K}.error.unchanged_routing`);
    expect(row('a').queryByRole('alert')).toBeNull();
  });

  it('a pending device update alone offers neither action', async () => {
    // own profile already set and the device update not confirmed: nothing here can tell why
    const half = sensor('h', 'Update pending', { outputsEditable: true, deviceUpdatePending: true });
    await mount(status([half, OLD_A]));
    expect(row('h').queryByRole('button', { name: `${K}.action` })).toBeNull();
    expect(screen.queryByRole('button', { name: `${K}.all.action` })).toBeNull();
    expect(row('a').getByRole('button', { name: `${K}.action` })).toBeTruthy();
  });

  it('reports a sensor with another change in progress apart from the failures', async () => {
    adoptApi.adoptAllSensors.mockResolvedValue({
      dataloggerId: 'logger-1',
      sensors: [
        { sensorUid: 'a', result: 'adopted', entityId: 'x', routingUnchanged: true },
        { sensorUid: 'b', result: 'failed', status: 409, error: 'device_update_pending', step: null },
      ],
    });
    await mount(status([OLD_A, OLD_B]));
    fireEvent.click(screen.getByRole('button', { name: `${K}.all.action` }));
    await waitFor(() => expect(toast.warning).toHaveBeenCalledWith(`${K}.all.in_progress {"adopted":1,"failed":0,"pending":1}`));
    expect(row('b').getByRole('alert').textContent).toBe(`${K}.error.outputs_pending`);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a refusal of the whole call is an error', async () => {
    adoptApi.adoptAllSensors.mockRejectedValue(refusal(409, { error: 'link_not_active' }));
    await mount(status([OLD_A, OLD_B]));
    fireEvent.click(screen.getByRole('button', { name: `${K}.all.action` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.reload`));
  });
});
