import { useRef, type ReactNode } from 'react';
import { WeatherPageReadsContext, createWeatherPageReads } from './weatherPageReads';

/**
 * Shares the weather reads of a page between its cards. `owner` is the
 * organisation and the person: what one of them was answered is never shown
 * to another.
 */
export function WeatherPageReadsProvider({ owner, children }: { owner: string; children: ReactNode }) {
  const reads = useRef<ReturnType<typeof createWeatherPageReads> | null>(null);
  const keptFor = useRef(owner);
  if (!reads.current) reads.current = createWeatherPageReads();
  if (keptFor.current !== owner) {
    // Another owner: a new store, so a request of the previous one that is still in flight lands nowhere.
    keptFor.current = owner;
    reads.current = createWeatherPageReads();
  }
  return <WeatherPageReadsContext.Provider value={reads.current}>{children}</WeatherPageReadsContext.Provider>;
}
