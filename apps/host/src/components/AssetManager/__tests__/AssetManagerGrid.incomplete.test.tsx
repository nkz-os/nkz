/** Entities list: an incomplete load is said above what did load, with a way to retry. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import type { UnifiedAsset } from '@/types/assets';

const parcel: UnifiedAsset = {
  id: 'urn:ngsi-ld:AgriParcel:p1', type: 'AgriParcel', name: 'North field', category: 'parcels', status: 'active', hasLocation: false, rawEntity: {},
};
const { state, refresh } = vi.hoisted(() => ({ state: { incomplete: true }, refresh: vi.fn() }));

vi.mock('@/hooks/useAssets', async (original) => ({
  ...(await original<typeof import('@/hooks/useAssets')>()),
  useAssets: () => ({
    assets: [parcel], filteredAssets: [parcel], selectedAssets: new Set<string>(),
    isLoading: false, isRefreshing: false, error: null, incomplete: state.incomplete,
    filters: { categories: [], types: [], statuses: [], search: '' }, setFilters: vi.fn(), resetFilters: vi.fn(),
    sort: { field: 'name', direction: 'asc' }, setSort: vi.fn(),
    countsByCategory: {}, countsByType: {}, totalCount: 1, filteredCount: 1,
    toggleAsset: vi.fn(), selectAll: vi.fn(), deselectAll: vi.fn(), isSelected: () => false,
    refresh, deleteAssets: vi.fn(), exportAssets: vi.fn(),
  }),
}));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: () => true }) }));
vi.mock('@/context/ViewerContext', () => ({ useViewer: () => ({ selectEntity: vi.fn() }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ success: vi.fn(), error: vi.fn() }) }));
vi.mock('@/hooks/useEntityDependencies', () => ({
  useEntityDependencies: () => ({ checkDependenciesBatch: vi.fn(async () => new Map()), shouldBlockDeletion: () => false, isChecking: false }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

import { AssetManagerGrid } from '../AssetManagerGrid';

describe('AssetManagerGrid incomplete load', () => {
  it('says the list is not everything, keeps what loaded and offers to retry', () => {
    state.incomplete = true;
    render(<AssetManagerGrid />);
    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain('entities.assets.load_incomplete');
    expect(screen.getByText('North field')).toBeTruthy();
    fireEvent.click(screen.getByText('entities.assets.retry'));
    expect(refresh).toHaveBeenCalled();
  });

  it('says nothing when every read answered', () => {
    state.incomplete = false;
    render(<AssetManagerGrid />);
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
