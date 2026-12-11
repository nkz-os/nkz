import { describe, expect, it } from 'vitest';
import { gapLimit, pointsFor, presetSpan, seriesPoints, timeTicks } from '../sensorSeries';

const H = 3_600_000;
const local = (...a: [number, number, number, number?, number?]) => new Date(...(a as [number, number, number, number, number])).getTime();
const span = (hours: number, to = local(2026, 11, 11, 13, 22)) => ({ from: to - hours * H, to });
const hm = (t: number) => `${new Date(t).getHours()}:${new Date(t).getMinutes()}`;

describe('timeTicks', () => {
  it.each([[2, '12:0'], [24, '0:0'], [7 * 24, '0:0'], [30 * 24, '0:0']])('%i h: round times inside the range', (hours, one) => {
    const s = span(hours);
    const ticks = timeTicks(s);
    expect(ticks.length).toBeGreaterThanOrEqual(3);
    expect(ticks.length).toBeLessThanOrEqual(8);
    ticks.forEach((k) => expect(k.t >= s.from && k.t <= s.to).toBe(true));
    expect(ticks.map((k) => hm(k.t))).toContain(one);
    expect([...ticks].sort((a, b) => a.t - b.t)).toEqual(ticks);
  });

  it('marks the change of day, and only it', () => {
    const ticks = timeTicks(span(24));
    expect(ticks.filter((k) => k.midnight).map((k) => hm(k.t))).toEqual(['0:0']);
    expect(timeTicks(span(2)).some((k) => k.midnight)).toBe(false);
  });

  it.each([0.1, 1, 5, 23, 25, 49, 73, 100, 150, 24 * 10, 24 * 45, 24 * 400])('%d h never crowds nor runs out', (hours) => {
    const n = timeTicks(span(hours)).length;
    expect(n).toBeGreaterThan(0);
    expect(n).toBeLessThanOrEqual(8);
  });
});

describe('seriesPoints', () => {
  const answer = {
    timestamps: ['2026-12-11T10:00:00+00:00', '2026-12-11T10:01:00+00:00', '2026-12-11T10:02:00+00:00'],
    attributes: { value_0: [1, null, 0], value_1: [0.5, null, null], value_2: [2, null, 3] },
  };

  it('drops the empty steps and keeps zero', () => {
    expect(seriesPoints(answer)).toEqual([
      { t: Date.parse(answer.timestamps[0]), value: 1, low: 0.5, high: 2 },
      { t: Date.parse(answer.timestamps[2]), value: 0, low: null, high: 3 },
    ]);
  });

  it('a step whose mean is not ready yet is left out, band and all', () => {
    expect(seriesPoints({ timestamps: answer.timestamps.slice(0, 2), attributes: { value_0: [1, null], value_1: [0, 4], value_2: [2, 6] } })).toHaveLength(1);
  });

  it('an answer without times is an error, not an empty history', () => {
    expect(() => seriesPoints({})).toThrow();
    expect(() => seriesPoints(null)).toThrow();
    expect(seriesPoints({ timestamps: [], attributes: {} })).toEqual([]);
  });
});

describe('gapLimit', () => {
  const at = (...t: number[]) => t.map((x) => ({ t: x, value: 1, low: null, high: null }));
  it('is three usual steps', () => {
    expect(gapLimit(at(0, 60, 120, 180, 900, 960))).toBe(180);
    expect([gapLimit([]), gapLimit(at(5))]).toEqual([0, 0]);
  });
});

it('asks for what each range needs', () => {
  expect((['2h', '24h', '7d', '30d'] as const).map((p) => pointsFor(presetSpan(p, 0)))).toEqual([120, 96, 168, 120]);
});
