/** A sensor reading for a list: short, but never rounded until its meaning is lost (0.231 is not 0.2). */
export function formatReading(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return String(value);
  if (Number.isInteger(value)) return String(value);
  const size = Math.abs(value);
  const short = size >= 10 ? value.toFixed(1) : size >= 1 ? value.toFixed(2) : value.toPrecision(3);
  return String(Number(short));
}
