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
