import { useCallback, useEffect, useState } from 'react';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useModules } from '@/context/ModuleContext';
import { useSlotRegistryOptional } from '@/context/SlotRegistry';
import { useModuleStatus } from '@/hooks/useModuleStatus';

/** The module that knows the official plots of Spain. The host only knows its name. */
export const LAND_REGISTRY_MODULE_ID = 'catastro-spain';
/** How long a module that is active may take to bring its widgets. */
export const PREPARING_LIMIT_MS = 15_000;

/**
 * What the outline step offers for touching a parcel on the map:
 * `ready`, a module brings its widget; `preparing`, it is active and still loading; `late`, it did
 * not arrive; `inactive`, `ActivateModuleHere` decides what to show; `none`, nothing at all.
 */
export type TouchParcelState = 'none' | 'ready' | 'preparing' | 'late' | 'inactive';

export interface TouchParcelOffer {
  state: TouchParcelState;
  /** The person can touch now, or after one step of their own: drawing comes second then. */
  usable: boolean;
  retry: () => void;
}

export function useTouchParcel(wanted: boolean): TouchParcelOffer {
  const registry = useSlotRegistryOptional();
  const { getModuleById, refresh } = useModules();
  const { hasAnyRole } = useAuth();
  const status = useModuleStatus(LAND_REGISTRY_MODULE_ID);
  const hasWidget = (registry?.getVisibleWidgets('parcel-outline').length ?? 0) > 0;
  const loading = status === 'installed' && !hasWidget && !getModuleById(LAND_REGISTRY_MODULE_ID)?.viewerSlots;

  const [late, setLate] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    setLate(false);
    if (!wanted || !loading) return;
    const timer = setTimeout(() => setLate(true), PREPARING_LIMIT_MS);
    return () => clearTimeout(timer);
  }, [wanted, loading, attempt]);

  const retry = useCallback(() => {
    setAttempt((n) => n + 1);
    void refresh();
  }, [refresh]);

  let state: TouchParcelState = 'none';
  if (wanted && registry) {
    if (hasWidget) state = 'ready';
    else if (loading) state = late ? 'late' : 'preparing';
    else if (status === 'missing' || status === 'unavailable') state = 'inactive';
  }
  const usable = state === 'ready' || state === 'preparing'
    || (state === 'inactive' && status === 'missing' && hasAnyRole(['PlatformAdmin', 'TenantAdmin']));
  return { state, usable, retry };
}
