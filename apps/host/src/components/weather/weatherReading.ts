/** What a weather card has instead of a reading. */
export type WeatherReading =
  | { kind: 'none' }
  | { kind: 'empty'; since: string | null }
  | { kind: 'failed'; retryAfter: number; at: number };

export const NO_READING: WeatherReading = { kind: 'none' };

/** Seconds still to wait before asking again makes sense. */
export function secondsLeft(reading: { retryAfter: number; at: number }, now: number): number {
  return Math.max(0, Math.ceil(reading.retryAfter - (now - reading.at) / 1000));
}
