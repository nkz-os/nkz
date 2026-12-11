import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const { get, setDate, drawn } = vi.hoisted(() => ({ get: vi.fn(), setDate: vi.fn(), drawn: { props: null as any } }));
vi.mock('@/services/api', () => ({ default: { getSensorSeries: get } }));
vi.mock('react-chartjs-2', () => ({ Line: (props: any) => { drawn.props = props; return <div data-testid="chart" />; } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ language: 'es', t: (k: string) => k }) }));
vi.mock('@/context/ViewerContext', () => ({ useViewer: () => ({ currentDate: new Date(0), setCurrentDate: setDate }) }));

import { SensorChart } from '../SensorChart';

const NOW = Date.parse('2026-12-11T12:00:00Z');
const H = 3_600_000;
const reading = { channel: 'airTemperature', value: 1, unit: '°C', observedAt: null, low: 'airTemperatureMin', high: 'airTemperatureMax' };
const ok = (values: (number | null)[] = [1, 2, null, 4]) => ({
  timestamps: values.map((_, i) => new Date(NOW - (values.length - i) * 60_000).toISOString()),
  attributes: { value_0: values, value_1: values.map((v) => v && v - 1), value_2: values.map((v) => v && v + 1) },
});
const settle = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const show = async (r = reading) => { const x = render(<SensorChart deviceId="d1" reading={r} name="Air" />); await settle(); return x; };
const press = async (name: string) => { fireEvent.click(screen.getByText(name)); await settle(); };
const span = () => get.mock.lastCall![2];

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); get.mockReset(); get.mockResolvedValue(ok()); setDate.mockReset(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe('SensorChart', () => {
  it('starts with the last two hours of the magnitude and its extremes', async () => {
    await show();
    const [device, r, range, points] = get.mock.calls[0];
    expect([device, r, range, points]).toEqual(['d1', { channel: 'airTemperature', low: 'airTemperatureMin', high: 'airTemperatureMax' }, { from: NOW - 2 * H, to: NOW }, 120]);
  });

  it('the axis spans what was asked, also when there is less data or none', async () => {
    await show();
    expect([drawn.props.options.scales.x.min, drawn.props.options.scales.x.max]).toEqual([NOW - 2 * H, NOW]);
    get.mockResolvedValue(ok([]));
    await press('viewer.chart.range_7d');
    expect(drawn.props.options.scales.x.min).toBe(NOW - 168 * H);
    expect(screen.getByText('viewer.chart.no_data')).toBeTruthy();
  });

  it.each([['24h', 24], ['7d', 168], ['30d', 720]])('%s', async (preset, hours) => {
    await show();
    await press(`viewer.chart.range_${preset}`);
    expect(span()).toEqual({ from: NOW - hours * H, to: NOW });
  });

  it('a silence is not drawn as a line', async () => {
    await show();
    const [mean, high, low] = drawn.props.data.datasets;
    expect(mean.data.map((p: any) => p.y)).toEqual([1, 2, 4]);
    expect([high.data[0].y, low.data[0].y, mean.tension]).toEqual([2, 0, 0]);
    expect(mean.spanGaps).toBe(3 * 60_000 * 2);
  });

  it('follows the clock', async () => {
    await show();
    await settle(60_000);
    expect(span().to).toBe(NOW + 60_000);
  });

  it('tells a failure from no data and keeps what it had', async () => {
    get.mockRejectedValue(new Error('503'));
    await show();
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(screen.queryByText('viewer.chart.no_data')).toBeNull();
    expect(screen.queryByTestId('chart')).toBeNull();
    get.mockResolvedValueOnce(ok());
    await settle(60_000);
    expect(screen.queryByRole('alert')).toBeNull();
    await settle(60_000);
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(drawn.props.data.datasets[0].data).toHaveLength(3);
  });

  it('a late answer never lands on another range', async () => {
    let late: (v: unknown) => void = () => {};
    get.mockImplementationOnce(() => new Promise((r) => { late = r; })).mockResolvedValueOnce(ok([7]));
    await show();
    await press('viewer.chart.range_24h');
    await act(async () => { late(ok()); });
    expect(drawn.props.data.datasets[0].data.map((p: any) => p.y)).toEqual([7]);
  });

  it('a custom range is asked once, when it is valid', async () => {
    await show();
    await press('viewer.chart.range_custom');
    const n = get.mock.calls.length;
    const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    fill('viewer.chart.from', '2026-12-05T10:00');
    fill('viewer.chart.to', '2026-12-04T10:00');
    expect(screen.getByRole('alert')).toBeTruthy();
    expect((screen.getByText('viewer.chart.apply').closest('button') as HTMLButtonElement).disabled).toBe(true);
    fill('viewer.chart.to', '2026-12-06T10:00');
    await press('viewer.chart.apply');
    expect(span()).toEqual({ from: new Date(2026, 11, 5, 10).getTime(), to: new Date(2026, 11, 6, 10).getTime() });
    await settle(600_000);
    expect(get).toHaveBeenCalledTimes(n + 1);
  });

  it('a click moves the date of the viewer to that point', async () => {
    await show();
    drawn.props.options.onClick({}, [{ datasetIndex: 0, index: 1 }]);
    expect(setDate).toHaveBeenCalledWith(new Date(NOW - 3 * 60_000));
  });

  it('a range over 92 days asks without extremes', async () => {
    await show();
    await press('viewer.chart.range_custom');
    const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    fill('viewer.chart.from', '2026-01-01T00:00');
    fill('viewer.chart.to', '2026-12-01T00:00');
    await press('viewer.chart.apply');
    expect(get.mock.lastCall![4]).toBe(false);
  });
});
