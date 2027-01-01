/**
 * What a page has already asked the weather service (and the lists the weather
 * cards need), kept while the page is open.
 *
 * The weather card and the agronomic panel sit on the same page and used to
 * ask separately: the same request twice, and again whenever one of them
 * re-rendered into a new load. Here a request is made once per page and
 * shared; two equal requests in flight are one. A failure is kept too, so
 * nothing asks again by itself: only `retry` (the button) or `refresh` do, and
 * not before the wait the service asked for has passed, whichever button it is.
 * Leaving the page forgets everything.
 */
import { createContext, useContext, useRef, useSyncExternalStore } from 'react';

export interface WeatherPageReads {
  /** Organisation and person the answers belong to; empty outside a page that says. */
  readonly owner: string;
  /** The answer for `key`: asked now if nobody asked before, shared otherwise. */
  once<T>(key: string, load: () => Promise<T>): Promise<T>;
  /** Forget what failed and tell every reader to load again. */
  retry(): void;
  /** Forget every weather answer (keys starting with `weather:`) and tell every reader to load again. */
  refresh(): void;
  /** Changes on each retry or refresh: readers load again when it does. */
  version(): number;
  subscribe(listener: () => void): () => void;
  /** The parcel chosen on this page, common to every card on it. */
  chosenParcel(): string | null;
  chooseParcel(parcelId: string | null): void;
}

interface Entry { promise: Promise<unknown>; failed: boolean; waitUntil: number }

const hasFailed = (value: unknown): boolean =>
  value !== null && typeof value === 'object' && (value as { state?: unknown }).state === 'failed';

/** When a failed answer may be asked again; one that states no wait, at once. */
function waitUntilOf(value: unknown): number {
  const { at, retryAfter } = value as { at?: unknown; retryAfter?: unknown };
  return typeof at === 'number' && typeof retryAfter === 'number' ? at + retryAfter * 1000 : 0;
}

export function createWeatherPageReads(owner = ''): WeatherPageReads {
  const entries = new Map<string, Entry>();
  const listeners = new Set<() => void>();
  let count = 0;
  let parcel: string | null = null;
  const waiting = (entry: Entry) => entry.failed && Date.now() < entry.waitUntil;
  const changed = () => { count += 1; listeners.forEach((listener) => listener()); };
  return {
    owner,
    once<T>(key: string, load: () => Promise<T>): Promise<T> {
      const kept = entries.get(key);
      if (kept) return kept.promise as Promise<T>;
      const entry: Entry = { promise: Promise.resolve(), failed: false, waitUntil: 0 };
      // A rejection and an answer that says "failed" are both kept: asking again is the person's decision.
      entry.promise = load().then(
        (value) => {
          entry.failed = hasFailed(value);
          if (entry.failed) entry.waitUntil = waitUntilOf(value);
          return value;
        },
        (error) => { entry.failed = true; throw error; },
      );
      entry.promise.catch(() => undefined);
      entries.set(key, entry);
      return entry.promise as Promise<T>;
    },
    retry() {
      for (const [key, entry] of entries) if (entry.failed && !waiting(entry)) entries.delete(key);
      changed();
    },
    refresh() {
      for (const [key, entry] of entries) if ((key.startsWith('weather:') || entry.failed) && !waiting(entry)) entries.delete(key);
      changed();
    },
    version: () => count,
    subscribe(listener) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    chosenParcel: () => parcel,
    chooseParcel(parcelId) { if (parcelId !== parcel) { parcel = parcelId; changed(); } },
  };
}

export const WeatherPageReadsContext = createContext<WeatherPageReads | null>(null);

/**
 * The reads of the page, and the number that changes when they must be asked
 * again. A card mounted outside a page that provides them keeps its own.
 */
export function useWeatherPageReads(): { reads: WeatherPageReads; version: number; chosenParcel: string | null } {
  const shared = useContext(WeatherPageReadsContext);
  const own = useRef<WeatherPageReads | null>(null);
  if (!shared && !own.current) own.current = createWeatherPageReads();
  const reads = (shared ?? own.current) as WeatherPageReads;
  const version = useSyncExternalStore(reads.subscribe, reads.version, reads.version);
  return { reads, version, chosenParcel: reads.chosenParcel() };
}
