/** Every way of saying "the elements changed" on the map page reaches both the map and the element list. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';

const viewer = vi.hoisted(() => ({ entityRefreshTrigger: 0 }));
vi.mock('@/context/ViewerContext', () => ({ useViewer: () => viewer }));

import { announceEntitySaved } from '@/components/EntityEditor/events';
import { AssetListMemoryProvider } from '../AssetListMemoryProvider';
import { useAssetListMemory } from '../assetListMemory';
import { useEntitiesChanged } from '../useEntitiesChanged';

const reload = vi.fn();
const listTold = vi.fn();

function page() {
  return renderHook(() => {
    const memory = useAssetListMemory();
    return { memory, changed: useEntitiesChanged(reload) };
  }, { wrapper: ({ children }: { children: ReactNode }) => <AssetListMemoryProvider owner="acme:user-1">{children}</AssetListMemoryProvider> });
}

beforeEach(() => {
  vi.clearAllMocks();
  viewer.entityRefreshTrigger = 0;
});

describe('elements changed on the map page', () => {
  it('does nothing until something changes', () => {
    const { result } = page();
    result.current.memory?.subscribe(listTold);
    expect(reload).not.toHaveBeenCalled();
    expect(listTold).not.toHaveBeenCalled();
  });

  it('tells the list and reloads the map when the page says so', () => {
    const { result } = page();
    result.current.memory?.subscribe(listTold);
    act(() => { result.current.changed(); });
    expect(reload).toHaveBeenCalledTimes(1);
    expect(listTold).toHaveBeenCalledWith('changed');
  });

  it('does the same when the editor saves an element', () => {
    const { result } = page();
    result.current.memory?.subscribe(listTold);
    act(() => announceEntitySaved('urn:ngsi-ld:AgriParcel:acme:p1', 'AgriParcel'));
    expect(reload).toHaveBeenCalledTimes(1);
    expect(listTold).toHaveBeenCalledWith('changed');
  });

  it('reloads the map, once, when the element list says it deleted something', () => {
    const { result } = page();
    result.current.memory?.subscribe(listTold);
    act(() => result.current.memory?.changedInList());
    expect(reload).toHaveBeenCalledTimes(1);
    expect(listTold).toHaveBeenCalledWith('changed-in-list');
  });

  it('does the same when a module asks the viewer to refresh after creating an element', () => {
    const { result, rerender } = page();
    result.current.memory?.subscribe(listTold);
    viewer.entityRefreshTrigger = 1;
    rerender();
    expect(reload).toHaveBeenCalledTimes(1);
    expect(listTold).toHaveBeenCalledTimes(1);
    rerender();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
