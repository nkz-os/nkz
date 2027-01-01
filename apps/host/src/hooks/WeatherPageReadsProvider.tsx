import { useState, type ReactNode } from 'react';
import { WeatherPageReadsContext, createWeatherPageReads } from './weatherPageReads';

function PageReads({ owner, children }: { owner: string; children: ReactNode }) {
  const [reads] = useState(() => createWeatherPageReads(owner));
  return <WeatherPageReadsContext.Provider value={reads}>{children}</WeatherPageReadsContext.Provider>;
}

/**
 * Shares the weather reads of a page between its cards. `owner` is the
 * organisation and the person: what one of them was answered is never shown
 * to another. A new owner mounts the cards again, because they also keep the
 * parcel and the reading in their own state.
 */
export function WeatherPageReadsProvider({ owner, children }: { owner: string; children: ReactNode }) {
  return <PageReads key={owner} owner={owner}>{children}</PageReads>;
}
