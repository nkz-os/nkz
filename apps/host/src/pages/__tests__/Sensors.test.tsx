/** The Sensors page: every registered sensor, wherever it is in the list, and its own deletion route. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const { get, del, toastError, wizard, navigate } = vi.hoisted(() => ({
  navigate: vi.fn(),
  get: vi.fn(), del: vi.fn(), toastError: vi.fn(), wizard: vi.fn(),
}));
vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));
vi.mock('axios', () => {
  const client = {
    get, delete: del, post: vi.fn(), patch: vi.fn(), put: vi.fn(), request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});
vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: () => true }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ success: vi.fn(), error: toastError }) }));
vi.mock('@/components/EntityWizard', () => ({
  EntityWizard: (p: { isOpen: boolean; initialEntityType?: string }) => { wizard(p); return null; },
}));

import { isCreatableType } from '@/components/EntityWizard/entityTypes';
import { wizardStartFor } from '@/components/EntityWizard/parcelEntry';
import { clearApiCache } from '@/services/api';
import { Sensors } from '../Sensors';

const prop = (value: unknown, observedAt?: string) => ({ type: 'Property', value, ...(observedAt ? { observedAt } : {}) });
const urn = (id: string) => `urn:ngsi-ld:Device:acme:${id}`;
const device = (id: string, extra: Record<string, unknown> = {}) => ({
  id: urn(id), type: 'Device', name: prop(`Probe ${id}`), deviceCategory: prop('sensor'), deviceState: prop('active'),
  mobility: prop('fixed'), deploymentId: prop('dep-1'), channelOverrides: prop({ a: 1 }),
  controlledAsset: { type: 'Relationship', object: ['urn:ngsi-ld:AgriParcel:acme:p1'] }, ...extra,
});

/** What the gateway's sensor list holds, paged; nothing is stored under the old sensor type. */
let held: unknown;
const rows = () => screen.queryAllByTitle('common.delete');
const show = async (first: string) => {
  render(<Sensors />);
  await screen.findByText(first);
};

beforeEach(() => {
  [get, del, toastError, wizard].forEach((f) => f.mockReset());
  clearApiCache();
  held = [];
  del.mockResolvedValue({});
  get.mockImplementation(async (url: string, cfg?: { params?: { limit: number; offset: number } }) => {
    if (url !== '/api/sensors') return { data: [], headers: {} };
    if (held instanceof Error) throw held;
    if (!Array.isArray(held)) return { data: held };
    const { limit, offset } = cfg!.params!;
    return { data: held.slice(offset, offset + limit) };
  });
});

describe('Sensors page', () => {
  it('lists the registered sensors, the older type too, and leaves the gateways out', async () => {
    held = [device('a'), device('gw', { deviceCategory: prop(['network']) }),
      { id: 'urn:ngsi-ld:AgriSensor:acme:old', type: 'AgriSensor', name: prop('Old one') }];
    await show('Probe a');
    expect(screen.getByText('Old one')).toBeTruthy();
    expect(screen.queryByText('Probe gw')).toBeNull();
    expect(rows()).toHaveLength(2);
  });

  it('shows the readings of a sensor, not its registration data, and the statistics last', async () => {
    const at = new Date().toISOString();
    held = [device('a', { airTemperature: prop(12.28, at), airTemperatureMin: prop(11, at), airTemperatureMax: prop(13, at), humidity: prop(74.3, at) })];
    await show('Probe a');
    expect(screen.getByTitle('airTemperature')).toBeTruthy();
    expect(screen.getByTitle('humidity')).toBeTruthy();
    for (const hidden of ['mobility', 'deploymentId', 'channelOverrides']) expect(screen.queryByTitle(hidden)).toBeNull();
    expect(screen.getByText('common.online')).toBeTruthy();
  });

  it('a sensor that never sent anything has no readings', async () => {
    held = [device('a')];
    await show('Probe a');
    expect(screen.getByText('sensors.no_data')).toBeTruthy();
  });

  describe('with more sensors than a page', () => {
    beforeEach(() => { held = Array.from({ length: 30 }, (_, i) => device(`s${i}`)); });
    const next = () => fireEvent.click(screen.getByText('sensors.pagination.next', { selector: '.sr-only' }).closest('button')!);

    it('pages through them all', async () => {
      await show('Probe s0');
      expect(rows()).toHaveLength(25);
      next();
      expect(rows()).toHaveLength(5);
      expect(screen.getByText('Probe s29')).toBeTruthy();
      expect(screen.getByText('sensors.pagination.next', { selector: '.sr-only' }).closest('button')!.disabled).toBe(true);
    });

    it('finds one of another page, by its name or its id, from any page', async () => {
      await show('Probe s0');
      next();
      fireEvent.change(screen.getByPlaceholderText('common.search'), { target: { value: 'probe S3' } });
      expect(rows()).toHaveLength(1);
      expect(screen.getByText('Probe s3')).toBeTruthy();
      fireEvent.change(screen.getByPlaceholderText('common.search'), { target: { value: ':s28' } });
      expect(screen.getByText('Probe s28')).toBeTruthy();
      fireEvent.change(screen.getByPlaceholderText('common.search'), { target: { value: 'nothing' } });
      expect(screen.getByText('sensors.no_sensors_found')).toBeTruthy();
    });
  });

  describe('opening a sensor', () => {
    const opened = `/entities?selectedEntity=${encodeURIComponent(urn('a'))}`;
    beforeEach(() => { navigate.mockClear(); held = [device('a')]; });

    it('opens it when the row is pressed anywhere', async () => {
      await show('Probe a');
      fireEvent.click(screen.getByText('Probe a'));
      expect(navigate).toHaveBeenCalledTimes(1);
      expect(navigate).toHaveBeenCalledWith(opened);
    });

    it('opens it with Enter on the row', async () => {
      await show('Probe a');
      fireEvent.keyDown(screen.getByText('Probe a').closest('tr') as HTMLElement, { key: 'Enter' });
      expect(navigate).toHaveBeenCalledWith(opened);
    });

    it('pressing delete does not open it, and the map button opens it once', async () => {
      await show('Probe a');
      fireEvent.click(rows()[0]);
      expect(navigate).not.toHaveBeenCalled();
      fireEvent.click(screen.getByTitle('sensors.view_on_map'));
      expect(navigate).toHaveBeenCalledTimes(1);
    });
  });

  async function confirmDeletion() {
    fireEvent.click(rows()[0]);
    const input = await screen.findByPlaceholderText('delete_dialog.confirm_word');
    fireEvent.change(input, { target: { value: 'delete_dialog.confirm_word' } });
    const buttons = within(input.closest('.fixed') as HTMLElement).getAllByRole('button');
    fireEvent.click(buttons[buttons.length - 1]);
  }

  it('deletes a registered sensor through its own route, and reads the list again', async () => {
    held = [device('a'), device('b')];
    await show('Probe a');
    del.mockImplementation(async () => { held = [device('b')]; return {}; });
    await confirmDeletion();
    await waitFor(() => expect(screen.queryByText('Probe a')).toBeNull());
    expect(del).toHaveBeenCalledTimes(1);
    expect(del.mock.calls[0][0]).toBe(`/api/sensors/devices/${encodeURIComponent(urn('a'))}`);
    expect(screen.getByText('Probe b')).toBeTruthy();
  });

  it('says why a sensor could not be deleted', async () => {
    held = [device('a')];
    await show('Probe a');
    del.mockRejectedValue(Object.assign(new Error('Request failed with status code 502'),
      { response: { status: 502, data: { error: 'IoT Agent unreachable' } } }));
    await confirmDeletion();
    // In the user's language; what the failing server says stays in the log.
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('sensors.delete_error. failure.unavailable'));
    expect(toastError.mock.calls.flat().join(' ')).not.toMatch(/IoT Agent|status code/);
    // The dialog is usable again: not left on «deleting».
    await waitFor(() => expect(screen.queryByText('delete_dialog.deleting')).toBeNull());
    expect(screen.getByText('Probe a', { selector: 'td *' })).toBeTruthy();
  });

  it('sends a new sensor to the 3D map, which opens the wizard on a type it can create', async () => {
    held = [device('a')];
    await show('Probe a');
    fireEvent.click(screen.getByText('sensors.new_sensor'));
    expect(navigate).toHaveBeenCalledWith('/entities?new=device&from=sensors');
    const { initialEntityType, skipTypeStep } = wizardStartFor({ kind: 'device' });
    expect(initialEntityType).toBe('Device');
    expect(skipTypeStep).toBe(false);
    expect(isCreatableType(initialEntityType!)).toBe(true);
  });

  it.each([['an error', new Error('down')], ['an unexpected answer', { error: 'x' }]])(
    'after %s it does not pass for an empty list', async (_, answer) => {
      held = answer;
      render(<Sensors />);
      expect(await screen.findByText('sensors.load_error')).toBeTruthy();
      expect(screen.queryByText('sensors.empty_title')).toBeNull();
      held = [device('a')];
      fireEvent.click(screen.getByText('common.refresh'));
      expect(await screen.findByText('Probe a')).toBeTruthy();
      expect(screen.queryByText('sensors.load_error')).toBeNull();
    });

  it('a failed second read keeps what was already read', async () => {
    held = [device('a')];
    await show('Probe a');
    held = new Error('down');
    fireEvent.click(screen.getByText('common.refresh'));
    expect(await screen.findByText('sensors.load_error')).toBeTruthy();
    expect(screen.getByText('Probe a')).toBeTruthy();
  });

  it('opens the map on the sensor', async () => {
    held = [device('a')];
    await show('Probe a');
    fireEvent.click(screen.getByTitle('sensors.view_on_map'));
    // ViewerContext reads this very parameter.
    expect(navigate).toHaveBeenCalledWith(`/entities?selectedEntity=${encodeURIComponent(urn('a'))}`);
  });

  it('a small reading keeps its digits', async () => {
    held = [device('a', { soilMoisture: prop(0.231, new Date().toISOString()) })];
    await show('Probe a');
    expect(screen.getByText('0.231')).toBeTruthy();
  });

  it('with no sensors, says so', async () => {
    await show('sensors.empty_title');
  });
});
