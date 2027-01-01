import { useMemo, useRef, type ReactNode } from 'react';
import { AssetListMemoryContext, type AssetListMemory, type RememberedAssets } from './assetListMemory';

/** Holds the element list's memory for as long as the map page is open (see assetListMemory). */
export function AssetListMemoryProvider({ owner, children }: { owner: string; children: ReactNode }) {
  const kept = useRef<RememberedAssets | null>(null);
  const keptFor = useRef(owner);
  const listeners = useRef(new Set<() => void>());
  if (keptFor.current !== owner) {
    keptFor.current = owner;
    kept.current = null;
  }

  const memory = useMemo<AssetListMemory>(() => ({
    recall: () => kept.current,
    remember: (assets, lastGood, stale) => { kept.current = { assets, lastGood: new Map(lastGood), stale }; },
    invalidate: () => {
      if (kept.current) kept.current = { ...kept.current, stale: true };
      listeners.current.forEach((listener) => listener());
    },
    subscribe: (onInvalidate) => {
      listeners.current.add(onInvalidate);
      return () => { listeners.current.delete(onInvalidate); };
    },
  }), []);

  return <AssetListMemoryContext.Provider value={memory}>{children}</AssetListMemoryContext.Provider>;
}
