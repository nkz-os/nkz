import { useLayoutEffect, useMemo, useRef, type ReactNode } from 'react';
import { AssetListMemoryContext, type AssetListMemory, type ReloadReason, type RememberedAssets } from './assetListMemory';

/** Holds the element list's memory for as long as the map page is open (see assetListMemory). */
export function AssetListMemoryProvider({ owner, children }: { owner: string; children: ReactNode }) {
  const kept = useRef<RememberedAssets | null>(null);
  const keptFor = useRef(owner);
  const ownerCount = useRef(0);
  const changeCount = useRef(0);
  const listeners = useRef(new Set<(reason: ReloadReason) => void>());
  // Emptied while rendering, so that nothing under this provider can read the previous owner's list.
  if (keptFor.current !== owner) {
    keptFor.current = owner;
    ownerCount.current += 1;
    kept.current = null;
  }

  // A list that is on screen when the owner changes drops what it shows before the browser paints, and reads again.
  const first = useRef(true);
  useLayoutEffect(() => {
    if (first.current) { first.current = false; return; }
    listeners.current.forEach((listener) => listener('owner'));
  }, [owner]);

  const memory = useMemo<AssetListMemory>(() => {
    const announce = (reason: ReloadReason) => {
      changeCount.current += 1;
      if (kept.current) kept.current = { ...kept.current, stale: true };
      listeners.current.forEach((listener) => listener(reason));
    };
    return {
    recall: () => kept.current,
    begin: () => ({ owner: ownerCount.current, changes: changeCount.current }),
    belongs: (ticket) => ticket.owner === ownerCount.current,
    remember: (ticket, assets, lastGood, incomplete) => {
      if (ticket.owner !== ownerCount.current) return;
      const stale = incomplete || ticket.changes !== changeCount.current;
      kept.current = { assets, lastGood: new Map(lastGood), stale };
    },
    invalidate: () => announce('changed'),
    changedInList: () => announce('changed-in-list'),
    subscribe: (onReload) => {
      listeners.current.add(onReload);
      return () => { listeners.current.delete(onReload); };
    },
  }; }, []);

  return <AssetListMemoryContext.Provider value={memory}>{children}</AssetListMemoryContext.Provider>;
}
