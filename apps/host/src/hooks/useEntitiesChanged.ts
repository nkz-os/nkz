import { useCallback, useEffect, useRef } from 'react';
import { onEntitySaved } from '@/components/EntityEditor/events';
import { useViewer } from '@/context/ViewerContext';
import { useAssetListMemory } from './assetListMemory';

/**
 * One way to say "the elements changed" on the map page: the element list is told (it keeps what it
 * loaded while its panel is closed) and the map's own entities are read again.
 *
 * It is called by the page after its own writes, and it listens to the two signals others send:
 * the editor's "saved" event and the viewer's refresh request, which is what a module uses after
 * it creates an element on its own.
 */
export function useEntitiesChanged(reload: () => unknown): () => unknown {
  const memory = useAssetListMemory();
  const { entityRefreshTrigger } = useViewer();

  const entitiesChanged = useCallback(() => {
    memory?.invalidate();
    return reload();
  }, [memory, reload]);

  useEffect(() => onEntitySaved(() => { entitiesChanged(); }), [entitiesChanged]);

  const seenTrigger = useRef(entityRefreshTrigger);
  useEffect(() => {
    if (seenTrigger.current === entityRefreshTrigger) return;
    seenTrigger.current = entityRefreshTrigger;
    entitiesChanged();
  }, [entityRefreshTrigger, entitiesChanged]);

  return entitiesChanged;
}
