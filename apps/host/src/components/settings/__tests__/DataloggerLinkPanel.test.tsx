import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { LinkOutput, LinkReportDetail, LinkSensor, LinkStatus } from '@/services/dataloggersApi';

const api = vi.hoisted(() => ({
  getLinkStatus: vi.fn(),
  activateLink: vi.fn(),
  stopOutput: vi.fn(),
  unpairDatalogger: vi.fn(),
  changeSensorOutputs: vi.fn(),
}));
const confirm = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));

vi.mock('@/services/dataloggersApi', async () => {
  const actual = await vi.importActual<typeof import('@/services/dataloggersApi')>('@/services/dataloggersApi');
  return { ...actual, ...api };
});
vi.mock('@/context/ConfirmContext', () => ({ useConfirm: () => confirm }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => toast }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k} ${JSON.stringify(o)}` : k),
    i18n: { language: 'en' },
  }),
}));

import { DataloggerLinkPanel } from '../DataloggerLinkPanel';

const K = 'dataloggers.link';
const POLL_MS = 15_000;

// Built from the complete example of the status payload (api-as-built 3.4), then varied per test.
function output(over: Partial<LinkOutput> & Pick<LinkOutput, 'outputUid' | 'name'>): LinkOutput {
  return {
    unit: null, valueType: 'Number', declared: true, duplicateName: false,
    proposal: null, problem: null, assigned: null, assignedProblem: null,
    ...over,
  };
}

function sensor(over: Partial<LinkSensor> & Pick<LinkSensor, 'sensorUid' | 'name'>): LinkSensor {
  return {
    description: null, state: 'pending', declared: true, active: true, readOnly: false,
    resumedAt: null, externalId: null, deviceUrn: null, deviceUpdatePending: false,
    windowSeconds: null, outputsEditable: false, outputs: [],
    ...over,
  };
}

const SOIL = sensor({
  sensorUid: '3b1f0c52-7a9e-4d2b-9c61-0e5a4f7d1a10',
  name: 'Soil probe',
  outputs: [
    output({ outputUid: 'a6c2e1b4-1d3f-4b0a-8f55-2c7d9e0b3a01', name: 'airTemperature', unit: '°C', proposal: { sdmAttribute: 'airTemperature', unitCode: 'CEL', statistics: ['mean'] } }),
    output({ outputUid: 'b7d3f2c5-2e40-4c1b-9a66-3d8eaf1c4b02', name: 'temp', unit: '°C', problem: 'no_parameter' }),
    output({ outputUid: 'c8e4a3d6-3f51-4d2c-8b77-4e9fb02d5c03', name: 'level', unit: 'furlongs', problem: 'unit_unknown' }),
  ],
});

const WIND_SPEED = 'd9f5b4e7-4062-4e3d-9c88-5fa0c13e6d04';
const WIND_DIR = 'e0a6c5f8-5173-4f4e-8d99-60b1d24f7e05';
const WIND = sensor({
  sensorUid: '5d2a1e74-9c0b-4f3d-8e72-1a6c3b9f2d20',
  name: 'Wind probe',
  description: 'Mast 2',
  state: 'connected',
  externalId: 'probe-a-3fa9c1',
  deviceUrn: 'urn:ngsi-ld:Device:tenant-a:probe-a-3fa9c1',
  windowSeconds: 60,
  outputsEditable: true,
  outputs: [
    output({ outputUid: WIND_SPEED, name: 'windSpeed', unit: 'm/s', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] } }),
    output({ outputUid: WIND_DIR, name: 'windDirection', unit: 'deg', assigned: { sdmAttribute: 'windDirection', statistics: ['last'] } }),
  ],
});

function makeStatus(over: Partial<LinkStatus> = {}): LinkStatus {
  return {
    paired: true,
    assignedUnavailable: false,
    routingState: 'platform',
    routingStale: false,
    lastSeenAt: '2026-12-09T10:15:02.418311+00:00',
    software: { name: 'dev-a-logger', version: '2.4.1' },
    declaration: { receivedAt: '2026-12-09T09:58:40.002114+00:00', error: null },
    routing: {
      version: 3,
      appliedVersion: 3,
      appliedResult: 'applied',
      appliedAt: '2026-12-09T10:02:11.730000+00:00',
      report: { version: 3, hash: 'h3', result: 'applied', reason: null, details: [] },
    },
    parameters: [
      { sdmAttribute: 'airTemperature', unitCode: 'CEL' },
      { sdmAttribute: 'windSpeed', unitCode: 'MTS' },
    ],
    sensors: [SOIL, WIND],
    ...over,
  };
}

function routing(over: Partial<LinkStatus['routing']>): LinkStatus['routing'] {
  return { ...makeStatus().routing, ...over };
}

function httpError(status: number, data: Record<string, unknown>) {
  return Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
}

const onPlace = vi.fn();
const onEdit = vi.fn();

async function mountPanel(status: LinkStatus = makeStatus()) {
  api.getLinkStatus.mockResolvedValue(status);
  const view = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
  await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalled());
  return view;
}

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const queryButton = (name: string | RegExp) => screen.queryByRole('button', { name });

beforeEach(() => {
  Object.values(api).forEach((m) => m.mockReset());
  confirm.mockReset().mockResolvedValue(true);
  toast.success.mockReset();
  toast.error.mockReset();
  onPlace.mockReset();
  onEdit.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('DataloggerLinkPanel: when it shows', () => {
  it('renders nothing while the logger was never paired', async () => {
    const { container } = await mountPanel(makeStatus({
      paired: false, routingState: null, sensors: [],
      routing: routing({ version: null, appliedVersion: null, appliedResult: null, report: null }),
    }));
    await act(async () => { await Promise.resolve(); });
    expect(container).toBeEmptyDOMElement();
  });

  it('shows new and connected sensors with counts', async () => {
    await mountPanel();
    expect(await screen.findByText(`${K}.new_sensors {"count":1}`)).toBeInTheDocument();
    expect(screen.getByText(`${K}.connected_sensors {"count":1}`)).toBeInTheDocument();
    const soil = screen.getByTestId('link-sensor-3b1f0c52-7a9e-4d2b-9c61-0e5a4f7d1a10');
    expect(soil).toHaveTextContent('Soil probe');
    expect(soil).toHaveTextContent(`${K}.output_count {"count":3}`);
    const wind = screen.getByTestId('link-sensor-5d2a1e74-9c0b-4f3d-8e72-1a6c3b9f2d20');
    expect(wind).toHaveTextContent('Wind probe');
    expect(wind).toHaveTextContent(`${K}.published_count {"count":2}`);
  });

  it('shows the state, the time last seen and the software version', async () => {
    await mountPanel();
    expect(await screen.findByText(`${K}.state.platform`)).toBeInTheDocument();
    expect(screen.getByText(/dataloggers\.link\.seen \{"time":"[^"]+ ago"\}/)).toBeInTheDocument();
    expect(screen.getByText(`${K}.software {"name":"dev-a-logger","version":"2.4.1"}`)).toBeInTheDocument();
  });

  it('place, finish placing and change outputs call their callbacks with the sensor', async () => {
    const half = sensor({ ...SOIL, sensorUid: 'half-1', name: 'Half placed', state: 'incomplete' });
    await mountPanel(makeStatus({ sensors: [SOIL, half, WIND] }));
    await screen.findByText('Soil probe');
    fireEvent.click(within(screen.getByTestId(`link-sensor-${SOIL.sensorUid}`)).getByRole('button', { name: `${K}.place.action` }));
    // The dialog needs the parameters the status offers: they travel with the sensor.
    expect(onPlace).toHaveBeenCalledWith(SOIL, makeStatus().parameters);
    fireEvent.click(within(screen.getByTestId('link-sensor-half-1')).getByRole('button', { name: `${K}.place.finish` }));
    expect(onPlace).toHaveBeenLastCalledWith(expect.objectContaining({ sensorUid: 'half-1' }), makeStatus().parameters);
    fireEvent.click(button(`${K}.edit.action`));
    // Like Place, it carries the parameters this status offers.
    expect(onEdit).toHaveBeenCalledWith(WIND, makeStatus().parameters);
  });

  it('offers Change outputs only for a connected sensor that is editable', async () => {
    const legacy = sensor({ ...WIND, sensorUid: 'legacy-1', name: 'Old probe', outputsEditable: false });
    await mountPanel(makeStatus({ sensors: [legacy] }));
    await screen.findByText('Old probe');
    expect(queryButton(`${K}.edit.action`)).toBeNull();
  });

  it('marks sensors the logger no longer declares, disabled ones and resumed ones', async () => {
    const gone = sensor({ ...WIND, sensorUid: 'gone-1', name: 'Gone', declared: false });
    const off = sensor({ ...WIND, sensorUid: 'off-1', name: 'Off', active: false });
    const back = sensor({ ...WIND, sensorUid: 'back-1', name: 'Back', resumedAt: '2026-12-08T10:00:00+00:00' });
    await mountPanel(makeStatus({ sensors: [gone, off, back] }));
    await screen.findByText('Gone');
    expect(within(screen.getByTestId('link-sensor-gone-1')).getByText(`${K}.badge.not_declared`)).toBeInTheDocument();
    expect(within(screen.getByTestId('link-sensor-off-1')).getByText(`${K}.badge.disabled`)).toBeInTheDocument();
    expect(within(screen.getByTestId('link-sensor-back-1')).getByText(/dataloggers\.link\.badge\.resumed \{"time":/)).toBeInTheDocument();
    expect(within(screen.getByTestId('link-sensor-off-1')).queryByText(`${K}.badge.not_declared`)).toBeNull();
  });

  it('lists an undeclared sensor that was never placed, with the badge, the hint and no Place button', async () => {
    const dropped = sensor({ ...SOIL, sensorUid: 'drop-1', name: 'Dropped', state: 'incomplete', declared: false });
    const dropped2 = sensor({ ...SOIL, sensorUid: 'drop-2', name: 'Dropped too', state: 'pending', declared: false });
    await mountPanel(makeStatus({ sensors: [SOIL, dropped, dropped2, WIND] }));
    await screen.findByText('Dropped');
    expect(screen.getByText(`${K}.new_sensors {"count":3}`)).toBeInTheDocument();
    for (const uid of ['drop-1', 'drop-2']) {
      const row = screen.getByTestId(`link-sensor-${uid}`);
      expect(within(row).getByText(`${K}.badge.not_declared`)).toBeInTheDocument();
      expect(row).toHaveTextContent(`${K}.sensor.undeclared_unplaced_hint`);
      expect(within(row).queryByRole('button')).toBeNull();
    }
    expect(within(screen.getByTestId(`link-sensor-${SOIL.sensorUid}`)).getByRole('button', { name: `${K}.place.action` })).toBeInTheDocument();
  });

  it('shows a read only badge on a new sensor', async () => {
    const ro = sensor({ ...SOIL, sensorUid: 'ro-1', name: 'Counter', readOnly: true });
    await mountPanel(makeStatus({ sensors: [ro] }));
    expect(await screen.findByText(`${K}.badge.read_only`)).toBeInTheDocument();
  });

  it('collapses a long list and shows the rest on request', async () => {
    const many = Array.from({ length: 14 }, (_, i) => sensor({ sensorUid: `s-${i}`, name: `Probe ${String(i).padStart(2, '0')}` }));
    await mountPanel(makeStatus({ sensors: many }));
    await screen.findByText('Probe 00');
    expect(screen.getAllByTestId(/^link-sensor-s-/)).toHaveLength(10);
    fireEvent.click(button(`${K}.list.show_all {"count":14}`));
    expect(screen.getAllByTestId(/^link-sensor-s-/)).toHaveLength(14);
    fireEvent.click(button(`${K}.list.show_less`));
    expect(screen.getAllByTestId(/^link-sensor-s-/)).toHaveLength(10);
  });
});

describe('DataloggerLinkPanel: declared_only and activation', () => {
  const declaredOnly = () => makeStatus({
    routingState: 'declared_only',
    routing: routing({ version: 0, appliedVersion: null, appliedResult: null, report: null }),
    sensors: [SOIL],
  });

  it('in declared_only offers the switch and disables Place with the reason', async () => {
    await mountPanel(declaredOnly());
    expect(await screen.findByText(`${K}.declared_only_intro`)).toBeInTheDocument();
    expect(button(`${K}.activate.action`)).toBeEnabled();
    const place = within(screen.getByTestId(`link-sensor-${SOIL.sensorUid}`)).getByRole('button', { name: `${K}.place.action` });
    expect(place).toBeDisabled();
    expect(screen.getByText(`${K}.place.needs_activation`)).toBeInTheDocument();
    fireEvent.click(place);
    expect(onPlace).not.toHaveBeenCalled();
  });

  it('activates after confirmation and reloads', async () => {
    await mountPanel(declaredOnly());
    api.activateLink.mockResolvedValue({ routingState: 'platform', routingVersion: 1 });
    fireEvent.click(await screen.findByRole('button', { name: `${K}.activate.action` }));
    await waitFor(() => expect(api.activateLink).toHaveBeenCalledTimes(1));
    expect(api.activateLink).toHaveBeenCalledWith('dl-1');
    expect(confirm).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
    expect(toast.success).toHaveBeenCalledWith(`${K}.activate.success`);
  });

  it('does nothing when the confirmation is declined', async () => {
    confirm.mockResolvedValue(false);
    await mountPanel(declaredOnly());
    fireEvent.click(await screen.findByRole('button', { name: `${K}.activate.action` }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(api.activateLink).not.toHaveBeenCalled();
  });

  it('shows not_paired and a routing failure, and stays in declared_only', async () => {
    await mountPanel(declaredOnly());
    api.activateLink.mockRejectedValueOnce(httpError(409, { error: 'not_paired' }));
    fireEvent.click(await screen.findByRole('button', { name: `${K}.activate.action` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.not_paired`));

    api.activateLink.mockRejectedValueOnce(httpError(502, { error: 'Routing could not be built', step: 'routing' }));
    fireEvent.click(button(`${K}.activate.action`));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.routing`));

    api.activateLink.mockRejectedValueOnce(httpError(500, { error: 'Request failed' }));
    fireEvent.click(button(`${K}.activate.action`));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.generic (Request failed)`));
    expect(screen.getByText(`${K}.declared_only_intro`)).toBeInTheDocument();
    expect(button(`${K}.activate.action`)).toBeEnabled();
  });
});

describe('DataloggerLinkPanel: routing line', () => {
  it('1: stale wins over everything and its retry calls activate and reloads', async () => {
    await mountPanel(makeStatus({
      routingStale: true,
      routing: routing({ version: 4, appliedVersion: 4, appliedResult: 'rejected', report: { version: 4, hash: 'h', result: 'rejected', reason: 'malformed', details: [] } }),
    }));
    expect(await screen.findByText(`${K}.routing.stale`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.rejected.title`)).toBeNull();
    expect(screen.queryByText(`${K}.routing.applied`)).toBeNull();
    api.activateLink.mockResolvedValue({ routingState: 'platform', routingVersion: 4 });
    fireEvent.click(button(`${K}.retry`));
    await waitFor(() => expect(api.activateLink).toHaveBeenCalledWith('dl-1'));
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
  });

  it('1: a failed retry shows a toast and the stale line stays', async () => {
    await mountPanel(makeStatus({ routingStale: true }));
    api.activateLink.mockRejectedValue(httpError(502, { error: 'Routing could not be built', step: 'routing' }));
    fireEvent.click(await screen.findByRole('button', { name: `${K}.retry` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.routing`));
    expect(screen.getByText(`${K}.routing.stale`)).toBeInTheDocument();
  });

  it('2: no line when no routing document exists yet (version 0 and null)', async () => {
    const { unmount } = await mountPanel(makeStatus({ routing: routing({ version: 0, appliedVersion: 0, appliedResult: 'applied' }) }));
    await screen.findByText('Wind probe');
    expect(screen.queryByText(`${K}.routing.applied`)).toBeNull();
    expect(screen.queryByText(`${K}.routing.pending`)).toBeNull();
    unmount();
    api.getLinkStatus.mockResolvedValue(makeStatus({ routing: routing({ version: null, appliedVersion: null, appliedResult: null }) }));
    render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    await screen.findByText('Wind probe');
    expect(screen.queryByText(`${K}.routing.applied`)).toBeNull();
    expect(screen.queryByText(`${K}.routing.pending`)).toBeNull();
  });

  it('3: shows the rejection of the current version with its reason', async () => {
    await mountPanel(makeStatus({
      routing: routing({ version: 3, appliedVersion: 3, appliedResult: 'rejected', report: { version: 3, hash: 'h', result: 'rejected', reason: 'omits_published', details: [] } }),
    }));
    expect(await screen.findByText(`${K}.rejected.title`)).toBeInTheDocument();
    expect(screen.getByText(`${K}.rejected.omits_published`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.routing.applied`)).toBeNull();
  });

  it('3: an unknown rejection reason takes the unknown text', async () => {
    await mountPanel(makeStatus({
      routing: routing({ appliedResult: 'rejected', report: { version: 3, hash: 'h', result: 'rejected', reason: 'brand_new' as never, details: [] } }),
    }));
    expect(await screen.findByText(`${K}.rejected.unknown`)).toBeInTheDocument();
  });

  it('4: shows applied when the logger reports the current version', async () => {
    await mountPanel();
    expect(await screen.findByText(`${K}.routing.applied`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.routing.pending`)).toBeNull();
  });

  it('5: shows pending until the logger reports the current version', async () => {
    await mountPanel(makeStatus({ routing: routing({ version: 3, appliedVersion: 2, appliedResult: 'applied' }) }));
    expect(await screen.findByText(`${K}.routing.pending`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.routing.applied`)).toBeNull();
  });

  it('5: a rejection of an older version is not shown', async () => {
    await mountPanel(makeStatus({
      routing: routing({
        version: 3, appliedVersion: 2, appliedResult: 'rejected',
        report: { version: 2, hash: 'h', result: 'rejected', reason: 'malformed', details: [{ outputUid: WIND_SPEED, problem: 'x' }] },
      }),
    }));
    expect(await screen.findByText(`${K}.routing.pending`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.rejected.title`)).toBeNull();
    expect(screen.queryByText(`${K}.rejected.malformed`)).toBeNull();
  });

  it('3: a report that names the same output twice lists both rows without a duplicate key (M1)', async () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    await mountPanel(makeStatus({
      routing: routing({
        version: 3, appliedVersion: 3, appliedResult: 'rejected',
        report: {
          version: 3, hash: 'h', result: 'rejected', reason: 'malformed',
          details: [{ outputUid: WIND_SPEED, problem: 'duplicate_output' }, { outputUid: WIND_SPEED, problem: 'duplicate_output' }],
        },
      }),
    }));
    expect(await screen.findAllByTestId(`link-rejection-${WIND_SPEED}`)).toHaveLength(2);
    expect(spy.mock.calls.some((c) => String(c[0]).includes('same key'))).toBe(false);
    spy.mockRestore();
  });

  it('3: details of a report of another version are not listed', async () => {
    await mountPanel(makeStatus({
      routing: routing({
        version: 3, appliedVersion: 3, appliedResult: 'rejected',
        report: { version: 2, hash: 'h', result: 'rejected', reason: 'malformed', details: [{ outputUid: WIND_SPEED, name: 'old-item', problem: 'x' }] },
      }),
    }));
    expect(await screen.findByText(`${K}.rejected.title`)).toBeInTheDocument();
    expect(screen.queryByText(/old-item/)).toBeNull();
  });
});

describe('DataloggerLinkPanel: rejection rows', () => {
  const FREE_UID = 'f1b7d6a9-6284-4a5f-9eaa-71c2e35a8f06';
  const LEGACY_UID = '0a1b2c3d-1111-4222-8333-444455556666';
  const legacy = sensor({
    sensorUid: 'legacy-1', name: 'Old probe', state: 'connected', outputsEditable: false,
    outputs: [output({ outputUid: LEGACY_UID, name: 'old-out', assigned: { sdmAttribute: 'airTemperature', statistics: ['mean'] } })],
  });
  const withFree = sensor({
    ...WIND,
    outputs: [...WIND.outputs, output({ outputUid: FREE_UID, name: 'extra', assigned: null })],
  });
  const rejected = (details: LinkReportDetail[]) => makeStatus({
    sensors: [withFree, legacy],
    routing: routing({ appliedResult: 'rejected', report: { version: 3, hash: 'h', result: 'rejected', reason: 'duplicate_output', details } }),
  });

  it('an assigned output of an editable sensor offers Change outputs', async () => {
    await mountPanel(rejected([{ outputUid: WIND_SPEED, name: 'windSpeed', problem: 'dup' }]));
    const row = await screen.findByTestId(`link-rejection-${WIND_SPEED}`);
    expect(row).toHaveTextContent('windSpeed');
    expect(within(row).queryByRole('button', { name: `${K}.stop.action` })).toBeNull();
    fireEvent.click(within(row).getByRole('button', { name: `${K}.edit.action` }));
    expect(onEdit).toHaveBeenCalledWith(withFree, makeStatus().parameters);
  });

  it('an assigned output of a non-editable sensor shows the hint and no button', async () => {
    await mountPanel(rejected([{ outputUid: LEGACY_UID, name: 'old-out', problem: 'dup' }]));
    const row = await screen.findByTestId(`link-rejection-${LEGACY_UID}`);
    expect(row).toHaveTextContent(`${K}.rejected.legacy_hint`);
    expect(within(row).queryByRole('button')).toBeNull();
  });

  it('an unassigned or unknown output offers Stop publishing, confirmed first', async () => {
    const UNKNOWN = '99999999-aaaa-4bbb-8ccc-dddddddddddd';
    await mountPanel(rejected([
      { outputUid: FREE_UID, name: 'extra', problem: 'dup' },
      { outputUid: UNKNOWN, problem: 'dup' },
    ]));
    api.stopOutput.mockResolvedValue(undefined);
    const row = await screen.findByTestId(`link-rejection-${FREE_UID}`);
    fireEvent.click(within(row).getByRole('button', { name: `${K}.stop.action` }));
    await waitFor(() => expect(api.stopOutput).toHaveBeenCalledWith('dl-1', FREE_UID));
    expect(confirm).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
    expect(within(screen.getByTestId(`link-rejection-${UNKNOWN}`)).getByRole('button', { name: `${K}.stop.action` })).toBeInTheDocument();
  });

  it('does not stop anything when the confirmation is declined', async () => {
    confirm.mockResolvedValue(false);
    await mountPanel(rejected([{ outputUid: FREE_UID, name: 'extra', problem: 'dup' }]));
    fireEvent.click(within(await screen.findByTestId(`link-rejection-${FREE_UID}`)).getByRole('button', { name: `${K}.stop.action` }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(api.stopOutput).not.toHaveBeenCalled();
  });

  it('output_is_assigned reloads the status', async () => {
    await mountPanel(rejected([{ outputUid: FREE_UID, name: 'extra', problem: 'dup' }]));
    api.stopOutput.mockRejectedValue(httpError(409, { error: 'output_is_assigned' }));
    fireEvent.click(within(await screen.findByTestId(`link-rejection-${FREE_UID}`)).getByRole('button', { name: `${K}.stop.action` }));
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
    expect(toast.error).toHaveBeenCalledWith(`${K}.error.output_assigned`);
  });
});

describe('DataloggerLinkPanel: a failed read (M2)', () => {
  it('says the status could not be loaded when nothing was read yet', async () => {
    api.getLinkStatus.mockRejectedValue(httpError(500, {}));
    render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    expect(await screen.findByText(`${K}.load_failed`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.refresh_failed`)).toBeNull();
  });

  it('keeps the last-known wording when a later read fails', async () => {
    vi.useFakeTimers();
    api.getLinkStatus.mockResolvedValueOnce(makeStatus());
    api.getLinkStatus.mockRejectedValue(httpError(500, {}));
    render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByText('Wind probe')).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
    expect(screen.getByText(`${K}.refresh_failed`)).toBeInTheDocument();
    expect(screen.queryByText(`${K}.load_failed`)).toBeNull();
  });
});

describe('DataloggerLinkPanel: pending device update', () => {
  const pending = (over: Partial<LinkSensor>) => sensor({ ...WIND, deviceUpdatePending: true, ...over });

  it('an editable sensor warns and retries with the body rebuilt from the status', async () => {
    const s = pending({
      windowSeconds: 300,
      outputs: [
        ...WIND.outputs,
        output({ outputUid: 'f1b7d6a9-6284-4a5f-9eaa-71c2e35a8f06', name: 'unpublished' }),
      ],
    });
    await mountPanel(makeStatus({ sensors: [s] }));
    const row = await screen.findByTestId(`link-sensor-${s.sensorUid}`);
    expect(row).toHaveTextContent(`${K}.device_update_pending`);
    expect(screen.getByText(`${K}.device_update_blocked {"names":"Wind probe"}`)).toBeInTheDocument();
    api.changeSensorOutputs.mockResolvedValue({ entity_id: 'x', externalId: 'y', outputs: [] });
    fireEvent.click(within(row).getByRole('button', { name: `${K}.retry` }));
    await waitFor(() => expect(api.changeSensorOutputs).toHaveBeenCalledTimes(1));
    expect(api.changeSensorOutputs).toHaveBeenCalledWith('dl-1', s.sensorUid, {
      windowSeconds: 300,
      outputs: [
        { outputUid: WIND_SPEED, sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] },
        { outputUid: WIND_DIR, sdmAttribute: 'windDirection', statistics: ['last'] },
      ],
    });
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
  });

  it('a failed retry shows the device update message and reloads', async () => {
    await mountPanel(makeStatus({ sensors: [pending({})] }));
    api.changeSensorOutputs.mockRejectedValue(httpError(502, { error: 'Device update pending', step: 'device_update' }));
    fireEvent.click(await screen.findByRole('button', { name: `${K}.retry` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.device_update`));
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
  });

  it('a retry refused with output_invalid names the output and points to Change outputs, never "try again" (R56)', async () => {
    await mountPanel(makeStatus({ sensors: [pending({})] }));
    api.changeSensorOutputs.mockRejectedValue(httpError(422, { error: 'output_invalid', outputUid: WIND_SPEED, problem: 'unit_mismatch' }));
    fireEvent.click(await screen.findByRole('button', { name: `${K}.retry` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.output_invalid {"name":"windSpeed"}`));
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
  });

  it('an output_invalid for an output the status does not list falls back to its uid', async () => {
    await mountPanel(makeStatus({ sensors: [pending({})] }));
    api.changeSensorOutputs.mockRejectedValue(httpError(422, { error: 'output_invalid', outputUid: 'gone-uid', problem: 'unit_mismatch' }));
    fireEvent.click(await screen.findByRole('button', { name: `${K}.retry` }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`${K}.error.output_invalid {"name":"gone-uid"}`));
  });

  it('offers no retry when an assigned output is no longer declared: a hint to Change outputs instead', async () => {
    const s = pending({
      outputs: [
        output({ outputUid: WIND_SPEED, name: 'windSpeed', declared: false, assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] } }),
        output({ outputUid: WIND_DIR, name: 'windDirection', assigned: { sdmAttribute: 'windDirection', statistics: ['last'] } }),
      ],
    });
    await mountPanel(makeStatus({ sensors: [s] }));
    const row = await screen.findByTestId(`link-sensor-${s.sensorUid}`);
    expect(row).toHaveTextContent(`${K}.device_update_pending`);
    expect(within(row).queryByRole('button', { name: `${K}.retry` })).toBeNull();
    expect(row).toHaveTextContent(`${K}.device_update_cannot_repeat`);
    expect(within(row).getByRole('button', { name: `${K}.edit.action` })).toBeInTheDocument();
  });

  it('keeps Retry when every assigned output is still declared (negative control)', async () => {
    const s = pending({
      outputs: [
        output({ outputUid: WIND_SPEED, name: 'windSpeed', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] } }),
        // An undeclared output that is NOT assigned is not sent, so it does not block the retry.
        output({ outputUid: WIND_DIR, name: 'windDirection', declared: false }),
      ],
    });
    await mountPanel(makeStatus({ sensors: [s] }));
    const row = await screen.findByTestId(`link-sensor-${s.sensorUid}`);
    expect(within(row).getByRole('button', { name: `${K}.retry` })).toBeInTheDocument();
    expect(row).not.toHaveTextContent('device_update_cannot_repeat');
  });

  it('a non-editable sensor shows the hint and no retry', async () => {
    const s = pending({ outputsEditable: false, windowSeconds: null });
    await mountPanel(makeStatus({ sensors: [s] }));
    const row = await screen.findByTestId(`link-sensor-${s.sensorUid}`);
    expect(row).toHaveTextContent(`${K}.device_update_pending`);
    expect(row).toHaveTextContent(`${K}.device_update_pending_legacy`);
    expect(queryButton(`${K}.retry`)).toBeNull();
    expect(queryButton(`${K}.edit.action`)).toBeNull();
  });

  it('no pending sensor, no blocking line', async () => {
    await mountPanel();
    await screen.findByText('Wind probe');
    expect(screen.queryByText(/device_update_blocked/)).toBeNull();
  });
});

describe('DataloggerLinkPanel: published outputs and their problems', () => {
  it('assignedUnavailable replaces the count of a non-editable sensor only', async () => {
    const legacy = sensor({ ...WIND, sensorUid: 'legacy-1', name: 'Old probe', outputsEditable: false, outputs: [output({ outputUid: 'u-1', name: 'o' })] });
    await mountPanel(makeStatus({ assignedUnavailable: true, sensors: [legacy, WIND] }));
    const old = await screen.findByTestId('link-sensor-legacy-1');
    expect(old).toHaveTextContent(`${K}.assigned_unknown`);
    expect(old).not.toHaveTextContent('published_count');
    expect(screen.getByTestId(`link-sensor-${WIND.sensorUid}`)).toHaveTextContent(`${K}.published_count {"count":2}`);
  });

  it('shows a warning badge for an output with an assigned problem', async () => {
    const s = sensor({
      ...WIND,
      outputs: [
        output({ outputUid: 'u-1', name: 'windSpeed', unit: 'knots', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] }, assignedProblem: 'unit_mismatch' }),
        output({ outputUid: 'u-2', name: 'odd', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] }, assignedProblem: 'weird' as never }),
      ],
    });
    await mountPanel(makeStatus({ sensors: [s], parameters: [{ sdmAttribute: 'windSpeed', unitCode: 'MTS', unit: 'm/s' }] as never }));
    const row = await screen.findByTestId(`link-sensor-${s.sensorUid}`);
    expect(within(row).getByText(`${K}.assigned_problem.item {"name":"windSpeed","problem":"dataloggers.link.assigned_problem.unit_mismatch {\\"parameter\\":\\"windSpeed\\",\\"expected\\":\\"m/s\\",\\"declared\\":\\"knots\\"}"}`)).toBeInTheDocument();
    expect(within(row).getByText(`${K}.assigned_problem.item {"name":"odd","problem":"dataloggers.link.assigned_problem.unknown"}`)).toBeInTheDocument();
  });
});

describe('DataloggerLinkPanel: declaration and unpaired states', () => {
  it('shows a rejected declaration with its reason and that the fix is in the logger', async () => {
    await mountPanel(makeStatus({ declaration: { receivedAt: null, error: 'too_many_sensors' } }));
    expect(await screen.findByText(`${K}.declaration_rejected.too_many_sensors`)).toBeInTheDocument();
    expect(screen.getByText(`${K}.declaration_fix`)).toBeInTheDocument();
  });

  it('an unknown declaration reason takes the unknown text', async () => {
    await mountPanel(makeStatus({ declaration: { receivedAt: null, error: 'something_new' } }));
    expect(await screen.findByText(`${K}.declaration_rejected.unknown`)).toBeInTheDocument();
  });

  it('not paired with history is read-only', async () => {
    const pendingSensor = sensor({ ...WIND, sensorUid: 'p-1', name: 'Waiting', deviceUpdatePending: true });
    await mountPanel(makeStatus({
      paired: false,
      routingStale: true,
      sensors: [SOIL, WIND, pendingSensor],
      routing: routing({ appliedResult: 'rejected', report: { version: 3, hash: 'h', result: 'rejected', reason: 'malformed', details: [{ outputUid: WIND_SPEED, problem: 'x' }] } }),
    }));
    expect(await screen.findByText(`${K}.state.not_paired`)).toBeInTheDocument();
    expect(screen.getByText(`${K}.not_paired_note`)).toBeInTheDocument();
    expect(screen.getByText('Soil probe')).toBeInTheDocument();
    expect(screen.getByText('Waiting')).toBeInTheDocument();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(screen.queryByText(`${K}.routing.stale`)).toBeNull();
  });

  it('not paired in declared_only offers no activation', async () => {
    await mountPanel(makeStatus({ paired: false, routingState: 'declared_only', sensors: [SOIL] }));
    await screen.findByText(`${K}.not_paired_note`);
    expect(queryButton(`${K}.activate.action`)).toBeNull();
  });
});

describe('DataloggerLinkPanel: unpair', () => {
  it('unpairs after confirmation and reloads', async () => {
    await mountPanel();
    api.unpairDatalogger.mockResolvedValue(undefined);
    fireEvent.click(await screen.findByRole('button', { name: `${K}.unpair.action` }));
    await waitFor(() => expect(api.unpairDatalogger).toHaveBeenCalledWith('dl-1'));
    expect(confirm).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
    expect(toast.success).toHaveBeenCalledWith(`${K}.unpair.success`);
  });

  it('declined: nothing is called', async () => {
    confirm.mockResolvedValue(false);
    await mountPanel();
    fireEvent.click(await screen.findByRole('button', { name: `${K}.unpair.action` }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(api.unpairDatalogger).not.toHaveBeenCalled();
  });
});

describe('DataloggerLinkPanel: reload after a dialog saved', () => {
  it('reads the status again as soon as reloadToken changes, not on the next poll', async () => {
    api.getLinkStatus.mockResolvedValue(makeStatus());
    const view = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={0} />);
    await screen.findByText('Soil probe');
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);
    api.getLinkStatus.mockResolvedValue(makeStatus({ sensors: [WIND] }));
    view.rerender(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={1} />);
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText('Soil probe')).toBeNull());
  });

  it('does not read again when it re-renders with the same token', async () => {
    api.getLinkStatus.mockResolvedValue(makeStatus());
    const view = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={3} />);
    await screen.findByText('Soil probe');
    view.rerender(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={3} />);
    await act(async () => { await Promise.resolve(); });
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);
  });

  it('a reload asked while a read is in flight is followed by another read', async () => {
    let release: (s: LinkStatus) => void = () => undefined;
    api.getLinkStatus.mockImplementationOnce(() => new Promise<LinkStatus>((r) => { release = r; }));
    const view = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={0} />);
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(1));
    api.getLinkStatus.mockResolvedValue(makeStatus({ sensors: [WIND] }));
    view.rerender(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={1} />);
    await act(async () => { release(makeStatus()); });
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(2));
  });
});

describe('DataloggerLinkPanel: polling', () => {
  it('polls every 15 s, keeps the last status on a failed poll and recovers', async () => {
    vi.useFakeTimers();
    api.getLinkStatus.mockResolvedValue(makeStatus());
    render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByText('Wind probe')).toBeInTheDocument();
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);

    api.getLinkStatus.mockRejectedValue(httpError(502, { error: 'Database error', step: 'db' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
    expect(api.getLinkStatus).toHaveBeenCalledTimes(2);
    expect(screen.getByText(`${K}.refresh_failed`)).toBeInTheDocument();
    expect(screen.getByText('Wind probe')).toBeInTheDocument();

    api.getLinkStatus.mockResolvedValue(makeStatus());
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
    expect(api.getLinkStatus).toHaveBeenCalledTimes(3);
    expect(screen.queryByText(`${K}.refresh_failed`)).toBeNull();
  });

  it('a 403 or 404 removes the content and stops polling', async () => {
    for (const code of [403, 404]) {
      vi.useFakeTimers();
      api.getLinkStatus.mockReset().mockResolvedValue(makeStatus());
      const { container, unmount } = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(screen.getByText('Wind probe')).toBeInTheDocument();
      api.getLinkStatus.mockRejectedValue(httpError(code, { error: 'x' }));
      await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
      expect(container).toBeEmptyDOMElement();
      await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS * 3); });
      expect(api.getLinkStatus).toHaveBeenCalledTimes(2);
      unmount();
    }
  });

  it('a reload asked after the panel is gone (403/404) reads nothing', async () => {
    api.getLinkStatus.mockRejectedValue(httpError(403, { error: 'x' }));
    const view = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={0} />);
    await waitFor(() => expect(api.getLinkStatus).toHaveBeenCalledTimes(1));
    await act(async () => { await Promise.resolve(); });
    view.rerender(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} reloadToken={1} />);
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);
    expect(view.container).toBeEmptyDOMElement();
  });

  it('skips a tick while a request is still in flight', async () => {
    vi.useFakeTimers();
    let resolveFirst: (s: LinkStatus) => void = () => undefined;
    api.getLinkStatus.mockReturnValueOnce(new Promise<LinkStatus>((r) => { resolveFirst = r; }));
    api.getLinkStatus.mockResolvedValue(makeStatus());
    render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS * 3); });
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);
    await act(async () => { resolveFirst(makeStatus()); await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
    expect(api.getLinkStatus).toHaveBeenCalledTimes(2);
  });

  it('clears the interval on unmount', async () => {
    vi.useFakeTimers();
    api.getLinkStatus.mockResolvedValue(makeStatus());
    const { unmount } = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
    await vi.advanceTimersByTimeAsync(POLL_MS * 2);
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);
  });

  it('does not update state or toast after unmount', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    let resolveStatus: (s: LinkStatus) => void = () => undefined;
    api.getLinkStatus.mockReturnValue(new Promise<LinkStatus>((r) => { resolveStatus = r; }));
    const { unmount, container } = render(<DataloggerLinkPanel dataloggerId="dl-1" onPlace={onPlace} onEdit={onEdit} />);
    unmount();
    await act(async () => { resolveStatus(makeStatus()); await Promise.resolve(); });
    expect(container).toBeEmptyDOMElement();
    expect(errors).not.toHaveBeenCalled();
    errors.mockRestore();
  });

  it('an action that finishes after unmount shows no toast and reads no status', async () => {
    await mountPanel();
    let finish: () => void = () => undefined;
    api.unpairDatalogger.mockReturnValue(new Promise<void>((r) => { finish = r; }));
    fireEvent.click(await screen.findByRole('button', { name: `${K}.unpair.action` }));
    await waitFor(() => expect(api.unpairDatalogger).toHaveBeenCalled());
    cleanup();
    await act(async () => { finish(); await Promise.resolve(); });
    expect(toast.success).not.toHaveBeenCalled();
    expect(api.getLinkStatus).toHaveBeenCalledTimes(1);
  });
});
