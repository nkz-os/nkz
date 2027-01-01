import { describe, expect, it } from 'vitest';
import { classifyPlaceFailure } from './placeOutcome';

const PLACE = 'dataloggers.link.place';
const EDIT = 'dataloggers.link.edit';
// Rejected promises of the real client are axios errors: { response: { status, data } }.
const axiosError = (status: number, data: Record<string, unknown>) => ({ response: { status, data } });
const classify = (err: unknown, mode: 'place' | 'edit') => classifyPlaceFailure(err, 'server text', mode);

describe('classifyPlaceFailure: the answers of confirm and outputs that mean the sensor or logger moved on (R47)', () => {
  it.each(['place', 'edit'] as const)('%s: 404 Sensor not found closes with the gone warning', (mode) => {
    expect(classify(axiosError(404, { error: 'Sensor not found' }), mode)).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${PLACE}.toast.gone` },
    });
  });
  it.each(['place', 'edit'] as const)('%s: 409 with step link closes with the link-changed warning', (mode) => {
    expect(classify(axiosError(409, { error: 'Datalogger link changed during placement', step: 'link' }), mode)).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${PLACE}.toast.link_changed` },
    });
  });
  it.each(['place', 'edit'] as const)('%s: 409 Datalogger is revoked closes with the revoked warning', (mode) => {
    expect(classify(axiosError(409, { error: 'Datalogger is revoked' }), mode)).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${PLACE}.toast.revoked` },
    });
  });
  it.each(['place', 'edit'] as const)('%s: 404 Datalogger not found closes with the datalogger-gone warning', (mode) => {
    expect(classify(axiosError(404, { error: 'Datalogger not found' }), mode)).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${PLACE}.toast.datalogger_gone` },
    });
  });
  it('a 404 of another resource is not taken for a vanished sensor or logger', () => {
    expect(classify(axiosError(404, { error: 'Parcel not found' }), 'place').kind).toBe('stay');
  });
});

describe('classifyPlaceFailure: edit mode (R51)', () => {
  it('502 step device_update closes with the unconfirmed-update warning', () => {
    expect(classify(axiosError(502, { error: 'Device update failed', step: 'device_update' }), 'edit')).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${PLACE}.device_update_unconfirmed` },
    });
  });
  it.each([500, 502, 503])('%i step routing closes and the panel offers the retry', (status) => {
    expect(classify(axiosError(status, { error: 'Routing could not be built', step: 'routing' }), 'edit')).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${EDIT}.toast.routing` },
    });
  });
  it.each([500, 502, 503])('%i step routing in place mode keeps the placement text', (status) => {
    expect(classify(axiosError(status, { error: 'Routing could not be built', step: 'routing' }), 'place')).toEqual({
      kind: 'close', toast: { level: 'warning', key: `${PLACE}.toast.routing` },
    });
  });
  it('409 sensor_not_connected closes', () => {
    expect(classify(axiosError(409, { error: 'sensor_not_connected' }), 'edit')).toEqual({
      kind: 'close', toast: { level: 'info', key: `${EDIT}.toast.not_connected` },
    });
  });
  it('409 adopt_pending closes and says a conversion is half done', () => {
    expect(classify(axiosError(409, { error: 'adopt_pending', step: 'adopt' }), 'edit')).toEqual({
      kind: 'close', toast: { level: 'warning', key: 'dataloggers.link.adopt.error.adopt_pending' },
    });
  });
  it('409 instance_profile_missing closes', () => {
    expect(classify(axiosError(409, { error: 'instance_profile_missing' }), 'edit')).toEqual({
      kind: 'close', toast: { level: 'info', key: `${EDIT}.toast.profile_missing` },
    });
  });
  it('422 output_invalid marks the row', () => {
    expect(classify(axiosError(422, { error: 'output_invalid', outputUid: 'u1', problem: 'unit_mismatch' }), 'edit')).toEqual({
      kind: 'row', outputUid: 'u1', problem: 'unit_mismatch',
    });
  });
  it('409 placement_in_progress and link_not_active stay open with their own text', () => {
    expect(classify(axiosError(409, { error: 'placement_in_progress' }), 'edit')).toEqual({ kind: 'stay', messageKey: `${PLACE}.error.in_progress` });
    expect(classify(axiosError(409, { error: 'link_not_active' }), 'edit')).toEqual({ kind: 'stay', messageKey: `${PLACE}.error.link_not_active` });
  });
  it.each([
    ['a 502 db error', axiosError(502, { error: 'Database error', step: 'db' })],
    ['a writer move', axiosError(409, { error: 'Sensors are being moved; try again in a few minutes', step: 'writer_move' })],
    ['a 400', axiosError(400, { error: 'outputs must be a non-empty list' })],
    ['a network failure', new Error('Network Error')],
  ])('%s stays open with the edit generic text and the server text', (_name, err) => {
    expect(classify(err, 'edit')).toEqual({ kind: 'stay', messageKey: `${EDIT}.error.generic`, detail: 'server text' });
  });
  it('the place-only answers are not special in edit mode', () => {
    expect(classify(axiosError(409, { error: 'placed_with_earlier_values' }), 'edit').kind).toBe('stay');
    expect(classify(axiosError(409, { error: 'sensor_not_placeable' }), 'edit').kind).toBe('stay');
  });
});

describe('classifyPlaceFailure: place mode keeps its table (R45)', () => {
  it('does not treat the edit-only answers as special', () => {
    expect(classify(axiosError(502, { error: 'Device update failed', step: 'device_update' }), 'place').kind).toBe('stay');
    expect(classify(axiosError(409, { error: 'sensor_not_connected' }), 'place').kind).toBe('stay');
  });
  it('the default mode is place', () => {
    expect(classifyPlaceFailure(axiosError(409, { error: 'sensor_not_placeable' }), '')).toEqual({
      kind: 'close', toast: { level: 'info', key: `${PLACE}.toast.not_placeable` },
    });
  });
});
