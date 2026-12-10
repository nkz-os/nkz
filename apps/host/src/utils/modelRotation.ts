/** Stored rotation as [heading, pitch, roll] in degrees; an old single number is the heading. */
export function rotationOf(value: unknown): [number, number, number] {
  if (Array.isArray(value)) {
    const [h, p, r] = value.map(v => (typeof v === 'number' && Number.isFinite(v) ? v : 0));
    return [h ?? 0, p ?? 0, r ?? 0];
  }
  return typeof value === 'number' && Number.isFinite(value) ? [value, 0, 0] : [0, 0, 0];
}
