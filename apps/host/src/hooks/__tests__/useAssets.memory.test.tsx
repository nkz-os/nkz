/** The element list keeps what it loaded while the map page is open: reopening the side panel asks for nothing. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';

const { api, parcelApi } = vi.hoisted(() => ({
  api: { listRobots: vi.fn(), listWeatherStations: vi.fn(), getSDMEntityInstances: vi.fn(), deleteSDMEntity: vi.fn() },
  parcelApi: { listParcels: vi.fn(), deleteParcel: vi.fn() },
}));
vi.mock('@/services/api', () => ({ default: api }));
vi.mock('@/services/parcelApi', () => ({ parcelApi }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({}) }));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() } }));

import { useAssets } from '../useAssets';
import { useAssetListMemory } from '../assetListMemory';
import { AssetListMemoryProvider } from '../AssetListMemoryProvider';

const north = { id: 'urn:ngsi-ld:AgriParcel:acme:p1', type: 'AgriParcel', name: 'North field' };
const south = { id: 'urn:ngsi-ld:AgriParcel:acme:p2', type: 'AgriParcel', name: 'South field' };
let parcels: unknown[] = [];
const reads = () => parcelApi.listParcels.mock.calls.length + api.listRobots.mock.calls.length
  + api.listWeatherStations.mock.calls.length + api.getSDMEntityInstances.mock.calls.length;

beforeEach(() => {
  vi.clearAllMocks();
  seen.length = 0;
  parcels = [north];
  parcelApi.listParcels.mockImplementation(async () => parcels);
  api.listRobots.mockResolvedValue([]);
  api.listWeatherStations.mockResolvedValue([]);
  api.getSDMEntityInstances.mockResolvedValue([]);
});

describe('the element list on the map page', () => {
  it('reads every source once, and nothing when the panel is opened again', async () => {
    let show = true;
    const { result, rerender } = renderHook(() => useAssetListMemory(), { wrapper: withList('acme:user-1', () => show) });
    await waitFor(() => expect(last().isLoading).toBe(false));
    const first = reads();
    expect(first).toBe(31);
    expect(last().assets.map((a) => a.id)).toEqual([north.id]);

    show = false; rerender();
    show = true; rerender();
    await act(async () => {});
    expect(reads()).toBe(first);
    expect(last().isLoading).toBe(false);
    expect(last().assets.map((a) => a.id)).toEqual([north.id]);
    expect(result.current).not.toBeNull();
  });

  it('shows an element created while the panel is open, without a page reload', async () => {
    const { result } = renderHook(() => useAssetListMemory(), { wrapper: withList('acme:user-1', () => true) });
    await waitFor(() => expect(last().isLoading).toBe(false));
    parcels = [north, south];
    act(() => result.current?.invalidate());
    await waitFor(() => expect(last().assets.map((a) => a.id)).toEqual([north.id, south.id]));
  });

  it('shows an element created while the panel was closed, as soon as it opens', async () => {
    let show = true;
    const { result, rerender } = renderHook(() => useAssetListMemory(), { wrapper: withList('acme:user-1', () => show) });
    await waitFor(() => expect(last().isLoading).toBe(false));
    show = false; rerender();
    parcels = [north, south];
    act(() => result.current?.invalidate());
    const before = reads();
    show = true; rerender();
    await waitFor(() => expect(last().assets.map((a) => a.id)).toEqual([north.id, south.id]));
    expect(reads()).toBe(before + 31);
  });

  it('no longer lists a deleted element, and remembers that', async () => {
    let show = true;
    const { rerender } = renderHook(() => useAssetListMemory(), { wrapper: withList('acme:user-1', () => show) });
    await waitFor(() => expect(last().isLoading).toBe(false));
    parcelApi.deleteParcel.mockImplementation(async () => { parcels = []; });
    await act(async () => { await last().deleteAssets([north.id]); });
    await waitFor(() => expect(last().assets).toEqual([]));
    const after = reads();
    show = false; rerender();
    show = true; rerender();
    await act(async () => {});
    expect(last().assets).toEqual([]);
    expect(reads()).toBe(after);
  });

  it('forgets everything when the signed-in person or organisation changes', async () => {
    let owner = 'acme:user-1';
    let show = true;
    const { rerender } = renderHook(() => useAssetListMemory(), { wrapper: withList(() => owner, () => show) });
    await waitFor(() => expect(last().isLoading).toBe(false));
    const first = reads();
    show = false; rerender();
    owner = 'demo-coop:user-2'; parcels = [south];
    show = true; rerender();
    // Nothing of the other organisation is shown, not even while loading.
    expect(last().assets).toEqual([]);
    await waitFor(() => expect(last().assets.map((a) => a.id)).toEqual([south.id]));
    expect(reads()).toBe(first + 31);
  });

  it('loads on every mount outside the map page, as before', async () => {
    const one = renderHook(() => useAssets());
    await waitFor(() => expect(one.result.current.isLoading).toBe(false));
    one.unmount();
    const two = renderHook(() => useAssets());
    await waitFor(() => expect(two.result.current.isLoading).toBe(false));
    expect(reads()).toBe(62);
  });
});

// --- the list, as the panel mounts it -------------------------------------------------
const seen: Array<ReturnType<typeof useAssets>> = [];
function last(): ReturnType<typeof useAssets> {
  return seen[seen.length - 1];
}
function List() {
  seen.push(useAssets());
  return null;
}
function withList(owner: string | (() => string), show: () => boolean) {
  return ({ children }: { children: ReactNode }) => (
    <AssetListMemoryProvider owner={typeof owner === 'function' ? owner() : owner}>{children}{show() ? <List /> : null}</AssetListMemoryProvider>
  );
}
