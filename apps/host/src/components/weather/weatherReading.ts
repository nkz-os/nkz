/** What a weather card has instead of a reading. */
export type WeatherReading =
  | { kind: 'none' }
  | { kind: 'empty'; since: string | null }
  | ({ kind: 'failed' } & RetryWait);

export const NO_READING: WeatherReading = { kind: 'none' };

/** A failure and the wait the service asked for. */
export interface RetryWait { retryAfter: number; at: number }

/** Seconds still to wait before asking again makes sense. */
export function secondsLeft(wait: RetryWait, now: number): number {
  return Math.max(0, Math.ceil(wait.retryAfter - (now - wait.at) / 1000));
}
