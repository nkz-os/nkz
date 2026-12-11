/** Time ranges, series and time axis of the sensor chart. */

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

export type Preset = '2h' | '24h' | '7d' | '30d';
export interface Span { from: number; to: number }
export interface SeriesPoint { t: number; value: number; low: number | null; high: number | null }

const PRESETS: Record<Preset, number> = { '2h': 2 * HOUR, '24h': DAY, '7d': 7 * DAY, '30d': 30 * DAY };
export const PRESET_NAMES = Object.keys(PRESETS) as Preset[];

export const presetSpan = (preset: Preset, now: number): Span => ({ from: now - PRESETS[preset], to: now });

/** Points to ask for. The server rounds the step up to one of its own: 1 min, 15 min, 1 h and 6 h. */
export function pointsFor({ from, to }: Span): number {
  return to - from <= 2 * HOUR ? 120 : to - from <= DAY ? 96 : to - from <= 7 * DAY ? 168 : 120;
}

/** The server gives the extremes of 92 days at most, in steps shorter than a day. */
export const hasExtremes = (s: Span): boolean => (s.to - s.from) / pointsFor(s) <= DAY / 2;

interface Answer { timestamps?: unknown; attributes?: Record<string, unknown> }

/** The points with a value, out of an answer whose columns are the mean, the minimum and the maximum. */
export function seriesPoints(answer: unknown): SeriesPoint[] {
  const { timestamps, attributes } = (answer ?? {}) as Answer;
  if (!Array.isArray(timestamps)) throw new Error('the series did not answer a list of times');
  const column = (i: number) => (Array.isArray(attributes?.[`value_${i}`]) ? (attributes[`value_${i}`] as unknown[]) : []);
  const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
  const [mean, low, high] = [column(0), column(1), column(2)];
  return timestamps.flatMap((time, i) => {
    const t = Date.parse(String(time));
    const value = num(mean[i]);
    return value === null || Number.isNaN(t) ? [] : [{ t, value, low: num(low[i]), high: num(high[i]) }];
  });
}

/** The longest silence drawn as a line: three usual steps of the series. A longer one is a gap. */
export function gapLimit(points: SeriesPoint[]): number {
  const steps = points.slice(1).map((p, i) => p.t - points[i].t).sort((a, b) => a - b);
  return steps.length === 0 ? 0 : 3 * steps[Math.floor(steps.length / 2)];
}

const SUBDAY_MINUTES = [5, 10, 15, 30, 60, 120, 180, 360, 720];
const DAY_STEPS = [1, 2, 5, 7, 14, 30, 60, 90, 180, 365];
const MAX_TICKS = 6;

export interface TimeTick { t: number; midnight: boolean }

/** Ticks on round local times, at most six; midnights are marked. */
export function timeTicks({ from, to }: Span): TimeTick[] {
  const start = new Date(from);
  const at = (days: number, minutes: number) =>
    new Date(start.getFullYear(), start.getMonth(), start.getDate() + days, 0, minutes).getTime();
  const inside = (t: number) => t >= from && t <= to;
  const days = Math.ceil((to - from) / DAY) + 1;

  for (const step of SUBDAY_MINUTES) {
    if ((to - from) / (step * 60_000) > MAX_TICKS) continue;
    const ticks: TimeTick[] = [];
    for (let d = 0; d <= days; d++) {
      for (let m = 0; m < 24 * 60; m += step) if (inside(at(d, m))) ticks.push({ t: at(d, m), midnight: m === 0 });
    }
    return ticks;
  }
  const step = DAY_STEPS.find((n) => (to - from) / (n * DAY) <= MAX_TICKS) ?? days;
  const ticks: TimeTick[] = [];
  for (let d = 1; d <= days; d += step) if (inside(at(d, 0))) ticks.push({ t: at(d, 0), midnight: true });
  return ticks;
}
