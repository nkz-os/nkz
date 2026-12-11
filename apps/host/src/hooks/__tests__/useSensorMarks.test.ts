import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, renderHook } from '@testing-library/react';

const { get, t } = vi.hoisted(() => ({
  get: vi.fn(),
  t: (k: string, p?: { n?: number }) => (k.startsWith('viewer.magnitude.') ? k : p?.n !== undefined ? `${k}(${p.n})` : k),
}));
vi.mock('@/services/api', () => ({ default: { getDeviceMeasurements: get } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ language: 'es', t }) }));

import { useSensorMarks } from '../useSensorMarks';

const NOW = Date.parse('2026-12-11T12:00:00Z');
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString();
const dm = (device: string, channel: string, value: number, min: number) => ({
  type: 'DeviceMeasurement', refDevice: { type: 'Relationship', object: device }, controlledProperty: { value: channel },
  measurementType: { value: channel }, numValue: { value, unitCode: 'CEL' }, dateObserved: { value: ago(min) },
});
const SENSORS = ['a', 'b', 'c'].map((id) => ({ id, type: 'Device' }));
const settle = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const show = async (sensors = SENSORS, active = true) => {
  const r = renderHook((p: { active: boolean }) => useSensorMarks(sensors, p.active), { initialProps: { active } });
  await settle();
  return r;
};

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); get.mockReset(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe('useSensorMarks', () => {
  it('each sensor gets the age and the value of its own reading', async () => {
    get.mockResolvedValue([dm('a', 'x', 14.1, 2), dm('b', 'x', 9, 60)]);
    const { result } = await show();
    expect(result.current.get('a')).toEqual({ band: 'live', text: 'x: 14,1 °C\nviewer.telemetry.age_minutes(2)' });
    expect(result.current.get('b')).toEqual({ band: 'late', text: 'x: 9 °C\nviewer.telemetry.age_hours(1)' });
    expect(result.current.get('c')).toEqual({ band: 'old', text: 'viewer.sensor_age.no_reading' });
  });

  it('never shows an old value under the colour of a recent one', async () => {
    get.mockResolvedValue([dm('a', 'aaa', 1, 5000), dm('a', 'zzz', 2, 1)]);
    expect((await show()).result.current.get('a')!.text).toContain('zzz: 2');
  });

  it('a failure says nothing of a sensor', async () => {
    get.mockRejectedValue(new Error('503'));
    expect((await show()).result.current.size).toBe(0);
  });

  it('readings get older while the server fails', async () => {
    get.mockResolvedValueOnce([dm('a', 'x', 1, 14)]).mockRejectedValue(new Error('503'));
    const { result } = await show();
    expect(result.current.get('a')!.band).toBe('live');
    await settle(60_000);
    expect(result.current.get('a')!.band).toBe('late');
  });

  it('says nothing of other types', async () => {
    get.mockResolvedValue([]);
    const { result } = await show([...SENSORS, { id: 'old', type: 'AgriSensor' }]);
    expect(result.current.has('old')).toBe(false);
  });

  it('asks only with the layer on and sensors to mark', async () => {
    await show(SENSORS, false);
    await show([{ id: 'old', type: 'AgriSensor' }]);
    expect(get).not.toHaveBeenCalled();
    get.mockResolvedValue([]);
    const r = await show();
    await settle(60_000);
    expect(get).toHaveBeenCalledTimes(2);
    r.rerender({ active: false });
    await settle(300_000);
    expect(get).toHaveBeenCalledTimes(2);
  });
});
