/**
 * The calendar day a forecast row belongs to, as `YYYY-MM-DD` where the person
 * is. A plain date is that day everywhere; a moment is the local day it falls
 * on. Never through `toISOString`, which answers the day in UTC: east of it,
 * local midnight is still the day before.
 */
export function forecastDay(observedAt: unknown): string | null {
  if (typeof observedAt !== 'string') return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(observedAt)) return observedAt;
  const at = new Date(observedAt);
  if (Number.isNaN(at.getTime())) return null;
  const two = (n: number) => String(n).padStart(2, '0');
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
}

/** What is known of a day. Each value is null when the service does not give it: never a 0 or a guess. */
export interface ForecastDay {
  day: string;
  maxC: number | null;
  minC: number | null;
  /** Rain probability as the service forecasts it, 0–100. */
  rainProbability: number | null;
  rainMm: number | null;
}

const numbers = (rows: Record<string, unknown>[], ...names: string[]): number[] => rows
  .flatMap((row) => names.map((name) => row[name]))
  .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));

const highest = (values: number[]): number | null => (values.length > 0 ? Math.max(...values) : null);

/** The days of a parcel forecast from today on, in order, five at most. */
export function dailyForecast(rows: readonly Record<string, unknown>[], now: Date): ForecastDay[] {
  const today = forecastDay(now.toISOString()) as string;
  const byDay = new Map<string, Record<string, unknown>[]>();
  for (const row of rows) {
    const day = forecastDay(row.observed_at);
    if (day && day >= today) byDay.set(day, [...(byDay.get(day) ?? []), row]);
  }
  return [...byDay.keys()].sort().slice(0, 5).map((day) => {
    const ofDay = byDay.get(day) ?? [];
    const temperatures = numbers(ofDay, 'temp_avg', 'temp_min', 'temp_max');
    const rain = numbers(ofDay, 'precip_mm');
    return {
      day,
      maxC: highest(temperatures),
      minC: temperatures.length > 0 ? Math.min(...temperatures) : null,
      rainProbability: highest(numbers(ofDay, 'precip_probability')),
      rainMm: rain.length > 0 ? rain.reduce((sum, mm) => sum + mm, 0) : null,
    };
  });
}
