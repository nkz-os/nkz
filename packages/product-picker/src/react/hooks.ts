/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import { useEffect, useState, useSyncExternalStore } from 'react';
import type { CatalogueState, CatalogueStore, CoverageState } from '../store';

/** The shared catalogue, loading it the first time a field needs it. */
export function useCatalogue(store: CatalogueStore): CatalogueState {
  const state = useSyncExternalStore(store.subscribe, store.getState, store.getState);
  useEffect(() => { void store.load(); }, [store]);
  return state;
}

const NONE: CoverageState = { status: 'none', coverage: null };

/** The products authorised for the crop chosen (`crop` as the source names it), or none without a crop. */
export function useCoverage(store: CatalogueStore, crop: string | undefined): CoverageState {
  const [answer, setAnswer] = useState<{ crop: string; state: CoverageState } | null>(null);
  useEffect(() => {
    if (!crop) return undefined;
    let current = true;
    void store.coverage(crop).then((state) => { if (current) setAnswer({ crop, state }); });
    return () => { current = false; };
  }, [store, crop]);
  if (!crop) return NONE;
  // The answer for another crop is never shown for this one.
  return answer?.crop === crop ? answer.state : { status: 'loading', coverage: null };
}
