import { createContext, useContext } from 'react';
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

/** When a load started: whose it is, and how many changes had been announced by then. */
export interface LoadTicket {
  owner: number;
  changes: number;
}

/**
 * Why a list on screen is told to read again: an element changed (the page already knows), the list itself
 * changed one (the page has to be told: its map draws those elements), or the list now belongs to someone else.
 */
export type ReloadReason = 'changed' | 'changed-in-list' | 'owner';

export interface AssetListMemory {
  recall: () => RememberedAssets | null;
  /** Taken before reading, handed back with the result. */
  begin: () => LoadTicket;
  /** False when the owner changed while the load was on its way: its result belongs to nobody here. */
  belongs: (ticket: LoadTicket) => boolean;
  /** Keeps a result. One that started before a change was announced is kept as stale; another owner's, not at all. */
  remember: (ticket: LoadTicket, assets: UnifiedAsset[], lastGood: Map<string, UnifiedAsset[]>, incomplete: boolean) => void;
  /** An element was created, changed or deleted: a list on screen reloads now, a closed one when it opens. */
  invalidate: () => void;
  /** The list deleted elements itself: the same, and the page learns of it too. */
  changedInList: () => void;
  subscribe: (onReload: (reason: ReloadReason) => void) => () => void;
}

export const AssetListMemoryContext = createContext<AssetListMemory | null>(null);

/** Null outside the map page: the list then loads on every mount, as it always did. */
export function useAssetListMemory(): AssetListMemory | null {
  return useContext(AssetListMemoryContext);
}
