// «Convert to own profile»: when it is offered and what each answer of the server means.
import { describe, expect, it } from 'vitest';
import type { LinkSensor } from '@/services/dataloggersApi';
import {
  adoptable, adoptAllMessage, adoptIsPending, adoptAllSummary, adoptDoneMessage, adoptFailureKind, adoptFailureMessage, canAdopt,
} from '../adopt';

const K = 'dataloggers.link.adopt';
const sensor = (over: Partial<LinkSensor>): LinkSensor => ({
  sensorUid: 's1', name: 'Probe', description: null, state: 'connected', declared: true, active: true, readOnly: false,
  resumedAt: null, externalId: 'probe-a', deviceUrn: 'urn:ngsi-ld:Device:tenant-a:probe-a', deviceUpdatePending: false,
  windowSeconds: null, outputsEditable: false, outputs: [],
  ...over,
});
const done = { sensorUid: 's1', entityId: 'urn:ngsi-ld:Device:tenant-a:probe-a' };
const routingError = { status: 502, error: 'x', step: 'routing' };

describe('when the button is offered', () => {
  it('needs a connected sensor with a device, on a shared profile, routed by the platform', () => {
    expect(canAdopt(sensor({}), 'platform')).toBe(true);
    expect(canAdopt(sensor({}), 'declared_only')).toBe(false);
    expect(canAdopt(sensor({}), null)).toBe(false);
    expect(canAdopt(sensor({ outputsEditable: true }), 'platform')).toBe(false);
    expect(canAdopt(sensor({ deviceUrn: null }), 'platform')).toBe(false);
    expect(canAdopt(sensor({ state: 'pending' }), 'platform')).toBe(false);
    expect(canAdopt(sensor({ state: 'incomplete' }), 'platform')).toBe(false);
  });
  it('lists only those sensors', () => {
    const list = [sensor({ sensorUid: 'a' }), sensor({ sensorUid: 'b', outputsEditable: true }), sensor({ sensorUid: 'c' })];
    expect(adoptable(list, 'platform').map((s) => s.sensorUid)).toEqual(['a', 'c']);
    expect(adoptable(list, 'declared_only')).toEqual([]);
  });
});

describe('a conversion left half done', () => {
  it('is told by the field alone; a server that omits it means no', () => {
    expect(adoptIsPending(sensor({ outputsEditable: true, deviceUpdatePending: true, adoptPending: true }))).toBe(true);
    expect(adoptIsPending(sensor({ outputsEditable: true, deviceUpdatePending: true, adoptPending: false }))).toBe(false);
    expect(adoptIsPending(sensor({ outputsEditable: true, deviceUpdatePending: true }))).toBe(false);
  });
  it('the refusal of an outputs change meanwhile has its own text', () => {
    expect(adoptFailureMessage({ status: 409, error: 'adopt_pending', step: 'adopt' })).toEqual({ tone: 'error', key: `${K}.error.adopt_pending` });
  });
});

describe('a 200 answer', () => {
  it('adopted is a success', () => {
    expect(adoptDoneMessage({ ...done, result: 'adopted', routingUnchanged: true })).toEqual({ tone: 'success', key: `${K}.result.adopted` });
  });
  it('already_adopted is neutral', () => {
    expect(adoptDoneMessage({ ...done, result: 'already_adopted' })).toEqual({ tone: 'info', key: `${K}.result.already_adopted` });
  });
  it('a routing error after converting is a warning, not a failure', () => {
    expect(adoptDoneMessage({ ...done, result: 'adopted', routingUnchanged: true, routingError }))
      .toEqual({ tone: 'warning', key: `${K}.result.routing_later` });
    expect(adoptDoneMessage({ ...done, result: 'adopted', routingUnchanged: true, routingError: { status: 502, error: 'Routing could not be rebuilt', step: null } }).tone)
      .toBe('warning');
  });
  it('changed routing is an error even though the sensor was converted', () => {
    expect(adoptDoneMessage({ ...done, result: 'adopted', routingUnchanged: false, routingError }))
      .toEqual({ tone: 'error', key: `${K}.result.routing_changed` });
  });
});

describe('a refusal', () => {
  const kind = (status: number | null, error: string | null, step: string | null = null) => adoptFailureKind({ status, error, step });
  it('names the one that would change what the logger publishes', () => {
    expect(kind(409, 'adopt_would_change_routing')).toBe('unchanged_routing');
  });
  it('asks to wait when another change is running', () => {
    expect(kind(409, 'whatever', 'device_profile')).toBe('busy');
    expect(kind(409, 'placement_in_progress')).toBe('busy');
    expect(kind(409, 'device_update_pending')).toBe('busy');
    expect(kind(409, 'Sensors are being moved; try again in a few minutes', 'writer_move')).toBe('busy');
  });
  it('does not invite a retry when the state is inconsistent', () => {
    expect(kind(409, 'device_profile_mismatch')).toBe('support');
    // should it arrive with the profile step too, the inconsistency wins over «busy»
    expect(kind(409, 'device_profile_mismatch', 'device_profile')).toBe('support');
    expect(kind(409, 'Device is on an instance profile of its own')).toBe('support');
    expect(kind(409, 'device_not_on_datalogger')).toBe('support');
  });
  it('says the state changed', () => {
    for (const error of ['link_not_active', 'sensor_not_connected', 'instance_profile_missing', 'sensor_changed', 'Profile belongs to another device', 'Profile code is in use']) {
      expect(kind(409, error)).toBe('reload');
    }
    expect(kind(404, 'Sensor not found')).toBe('reload');
  });
  it('says a failure of an outside service can be repeated', () => {
    expect(kind(502, 'bad gateway', 'routing')).toBe('again');
    expect(kind(500, 'unexpected', 'adopt')).toBe('again');
    expect(kind(null, null)).toBe('again');
    expect(kind(409, 'something new')).toBe('again');
  });
  it('covers role and the identifier that is too long', () => {
    expect(kind(403, null)).toBe('forbidden');
    expect(kind(400, 'profile code cannot be part of a DeviceModel id')).toBe('too_long');
  });
  it('is always shown as an error with its own text', () => {
    expect(adoptFailureMessage({ status: 409, error: 'adopt_would_change_routing', step: null }))
      .toEqual({ tone: 'error', key: `${K}.error.unchanged_routing` });
  });
});

describe('the whole logger', () => {
  const failed = (sensorUid: string, error: string) => ({ sensorUid, result: 'failed' as const, status: 409, error, step: null });
  it('counts what changed and keeps the reason of each failure', () => {
    const summary = adoptAllSummary([
      { ...done, sensorUid: 'a', result: 'adopted', routingUnchanged: true },
      { ...done, sensorUid: 'b', result: 'already_adopted' },
      failed('c', 'adopt_would_change_routing'),
    ]);
    expect(summary.adopted).toBe(1);
    expect(summary.failed).toEqual([{ sensorUid: 'c', message: { tone: 'error', key: `${K}.error.unchanged_routing` } }]);
    expect(adoptAllMessage(summary)).toEqual({ tone: 'warning', key: `${K}.all.partial` });
  });
  it('is an error when nothing was converted and something failed', () => {
    expect(adoptAllMessage(adoptAllSummary([failed('c', 'sensor_changed')]))).toEqual({ tone: 'error', key: `${K}.all.partial` });
  });
  it('is a success when every sensor was converted', () => {
    expect(adoptAllMessage(adoptAllSummary([{ ...done, result: 'adopted', routingUnchanged: true }])))
      .toEqual({ tone: 'success', key: `${K}.all.done` });
  });
  it('warns when a converted sensor carries a routing error', () => {
    expect(adoptAllMessage(adoptAllSummary([{ ...done, result: 'adopted', routingUnchanged: true, routingError }])))
      .toEqual({ tone: 'warning', key: `${K}.all.attention` });
  });
  it('counts a sensor with an unconfirmed device update as in progress, not as a failure', () => {
    const summary = adoptAllSummary([
      { ...done, sensorUid: 'a', result: 'adopted', routingUnchanged: true },
      failed('p', 'device_update_pending'),
    ]);
    expect(summary.failed).toEqual([]);
    expect(summary.inProgress).toEqual([{ sensorUid: 'p', message: { tone: 'warning', key: `${K}.error.outputs_pending` } }]);
    expect(adoptAllMessage(summary)).toEqual({ tone: 'warning', key: `${K}.all.in_progress` });
    // nothing converted and nothing failed: it is information, not an error
    expect(adoptAllMessage(adoptAllSummary([failed('p', 'device_update_pending')]))).toEqual({ tone: 'info', key: `${K}.all.in_progress` });
  });
  it('reads the `pending` entry (no status, no step) the same way', () => {
    const summary = adoptAllSummary([
      { ...done, sensorUid: 'a', result: 'adopted', routingUnchanged: true },
      { sensorUid: 'p', result: 'pending', error: 'device_update_pending' },
    ]);
    expect(summary.failed).toEqual([]);
    expect(summary.inProgress.map((r) => r.sensorUid)).toEqual(['p']);
    expect(adoptAllMessage(summary).key).toBe(`${K}.all.in_progress`);
  });
  it('a real failure still wins over a sensor in progress', () => {
    const summary = adoptAllSummary([failed('p', 'device_update_pending'), failed('c', 'adopt_would_change_routing')]);
    expect(adoptAllMessage(summary)).toEqual({ tone: 'error', key: `${K}.all.partial` });
  });
  it('says so when there was nothing to convert', () => {
    expect(adoptAllMessage(adoptAllSummary([{ ...done, result: 'already_adopted' }]))).toEqual({ tone: 'info', key: `${K}.all.nothing` });
  });
});
