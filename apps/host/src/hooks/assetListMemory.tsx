import { createContext, useContext, useMemo, useRef, type ReactNode } from 'react';
import type { UnifiedAsset } from '@/types/assets';

/**
 * What the element list loaded, kept while the map page is open.
 *
 * A closed side panel unmounts its content, so without this the list read every element type
 * again each time the panel was opened. The memory lives with the page, under one owner (the
 * signed-in person and their organisation): it is gone when the page is left and it is emptied
 * if the owner changes, so nothing is ever shown to someone else.
 */
export interface RememberedAssets {
  assets: UnifiedAsset[];
  /** What each source gave the last time it answered. */
  lastGood: Map<string, UnifiedAsset[]>;
  /** Something changed since (or a read was missing): read again at the next chance. */
  stale: boolean;
}

export interface AssetListMemory {
  recall: () => RememberedAssets | null;
  remember: (assets: UnifiedAsset[], lastGood: Map<string, UnifiedAsset[]>, stale: boolean) => void;
  /** An element was created, changed or deleted: a list on screen reloads now, a closed one when it opens. */
  invalidate: () => void;
  subscribe: (onInvalidate: () => void) => () => void;
}

const AssetListMemoryContext = createContext<AssetListMemory | null>(null);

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

/** Null outside the map page: the list then loads on every mount, as it always did. */
export function useAssetListMemory(): AssetListMemory | null {
  return useContext(AssetListMemoryContext);
}
