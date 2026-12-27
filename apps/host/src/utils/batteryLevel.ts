/**
 * Battery level as a whole percentage, or null when it is not known.
 *
 * SDM `Device.batteryLevel` is a fraction from 0 to 1, with -1 meaning "cannot be
 * determined". A reading that carries the percent unit code (`P1`, or `%`) is
 * already a percentage. Without a unit, a value above 1 cannot be a fraction, so
 * it is read as a percentage; a value from 0 to 1 is always read as a fraction.
 */
export function batteryPercent(value: unknown, unitCode?: string | null): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return null;
  const isPercent = unitCode === 'P1' || unitCode === '%' || (!unitCode && value > 1);
  const percent = isPercent ? value : value * 100;
  if (percent > 100) return null;
  return Math.round(percent);
}
