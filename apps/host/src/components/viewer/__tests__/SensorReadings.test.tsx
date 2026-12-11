import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { getDeviceMeasurements: get } }));
const WORDS: Record<string, string> = { 'viewer.magnitude.airTemperature': 'Air temperature' };
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ language: 'en', t: (k: string, v?: { age?: string; n?: number }) =>
    (v?.age ? `last ${v.age}` : v?.n !== undefined ? `${v.n} ${k.split('_').pop()}` : WORDS[k] ?? k) }),
}));

vi.mock('../SensorChart', () => ({ SensorChart: (p: { name: string }) => <p>chart of {p.name}</p> }));

import { SensorReadings } from '../SensorReadings';

const NOW = Date.parse('2026-12-11T12:00:00Z');
const dm = (channel: string, value: number, unitCode: string, minutesAgo: number) => ({
  controlledProperty: { value: channel }, measurementType: { value: channel }, numValue: { value, unitCode },
  dateObserved: { value: new Date(NOW - minutesAgo * 60_000).toISOString() },
});
const settle = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const show = async (id = 'd1') => { const r = render(<SensorReadings deviceId={id} />); await settle(); return r; };
const dot = (c: HTMLElement) => c.querySelector('.rounded-full')?.className ?? '';

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); get.mockReset(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe('SensorReadings', () => {
  it('shows every magnitude, in words when it has a name, with unit and own age', async () => {
    get.mockResolvedValue([dm('airTemperature', 14.07, 'CEL', 2), dm('photosyntheticPhotonFluxDensity', 101.6, 'C62', 90)]);
    await show();
    ['Air temperature', '14.1', '°C', 'photosynthetic Photon Flux Density', '101.6', '2 minutes', '1 hours'].forEach((s) => expect(screen.getByText(s)).toBeTruthy());
    expect(screen.queryByText('C62')).toBeNull();
    expect(screen.getByText('last 2 minutes')).toBeTruthy();
  });

  it.each([[2, 'bg-nkz-success'], [30, 'bg-nkz-warning'], [300, 'bg-nkz-danger']])('%i minutes old is %s', async (minutes, colour) => {
    get.mockResolvedValue([dm('x', 1, 'CEL', minutes)]);
    const { container } = await show();
    expect(dot(container)).toContain(colour);
  });

  it('a sensor that stopped grows old though it keeps being asked', async () => {
    get.mockResolvedValue([dm('x', 1, 'CEL', 2)]);
    const { container } = await show();
    await settle(20 * 60_000);
    expect(get.mock.calls.length).toBeGreaterThan(15);
    expect(screen.getByText('last 22 minutes')).toBeTruthy();
    expect(dot(container)).toContain('bg-nkz-warning');
  });

  it('charts the magnitude that is pressed', async () => {
    get.mockResolvedValue([dm('airTemperature', 14, 'CEL', 2), dm('x', 1, 'CEL', 2), { ...dm('y', 0, 'CEL', 2), numValue: undefined, textValue: { value: 'open' } }]);
    await show();
    expect(screen.getByText('chart of Air temperature')).toBeTruthy();
    fireEvent.click(screen.getByText('x'));
    expect(screen.getByText('chart of x')).toBeTruthy();
    fireEvent.click(screen.getByText('y'));
    expect(screen.getByText('chart of x')).toBeTruthy();
  });

  it('no data is said, without a light', async () => {
    get.mockResolvedValue([]);
    const { container } = await show();
    expect(screen.getByText('viewer.telemetry.no_data')).toBeTruthy();
    expect(dot(container)).toBe('');
  });

  it('a failure is told apart from no data, and keeps the last readings', async () => {
    get.mockRejectedValueOnce(new Error('503'));
    await show();
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(screen.queryByText('viewer.telemetry.no_data')).toBeNull();
    get.mockResolvedValueOnce([dm('x', 7, 'CEL', 1)]);
    await settle(60_000);
    expect(screen.queryByRole('alert')).toBeNull();
    get.mockRejectedValueOnce(new Error('503'));
    await settle(60_000);
    expect(screen.getByText('7')).toBeTruthy();
    expect(screen.getByRole('alert')).toBeTruthy();
  });

  it('never shows one sensor the readings of another', async () => {
    let late: (v: unknown[]) => void = () => {};
    get.mockImplementation((id: string) => (id === 'd1' ? new Promise((r) => { late = r; }) : Promise.resolve([dm('b', 2, 'CEL', 1)])));
    const { rerender } = await show('d1');
    rerender(<SensorReadings deviceId="d2" />);
    await settle();
    await act(async () => { late([dm('a', 1, 'CEL', 1)]); });
    expect(screen.getByText('b')).toBeTruthy();
    expect(screen.queryByText('a')).toBeNull();
  });

  it('stops asking when closed', async () => {
    get.mockResolvedValue([]);
    const { unmount } = await show();
    unmount();
    const n = get.mock.calls.length;
    await settle(300_000);
    expect(get).toHaveBeenCalledTimes(n);
  });
});
