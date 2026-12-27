import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { UnifiedAsset } from '@/types/assets';

const parcel: UnifiedAsset = {
  id: 'urn:ngsi-ld:AgriParcel:p1',
  type: 'AgriParcel',
  name: 'North field',
  category: 'parcels',
  status: 'active',
  hasLocation: false,
  rawEntity: {},
};

const zone: UnifiedAsset = {
  id: 'urn:ngsi-ld:AgriParcelZone:p1:z1',
  type: 'AgriParcelZone',
  name: 'North quadrant',
  category: 'parcels',
  status: 'active',
  hasLocation: false,
  parentId: parcel.id,
  rawEntity: {},
};

const crop: UnifiedAsset = {
  id: 'urn:ngsi-ld:AgriCrop:c1',
  type: 'AgriCrop',
  name: 'Wheat',
  category: 'vegetation',
  status: 'active',
  hasLocation: false,
  rawEntity: {},
};

const { deleteAssets, toastSuccess, toastError } = vi.hoisted(() => ({ deleteAssets: vi.fn(), toastSuccess: vi.fn(), toastError: vi.fn() }));

vi.mock('@/hooks/useAssets', async (original) => ({
  ...(await original<typeof import('@/hooks/useAssets')>()),
  useAssets: () => ({
    assets: [parcel, zone, crop],
    filteredAssets: [parcel, zone, crop],
    selectedAssets: new Set<string>(),
    isLoading: false,
    isRefreshing: false,
    error: null,
    filters: { categories: [], types: [], statuses: [], search: '' },
    setFilters: vi.fn(),
    resetFilters: vi.fn(),
    sort: { field: 'name', direction: 'asc' },
    setSort: vi.fn(),
    countsByCategory: {},
    countsByType: {},
    totalCount: 3,
    filteredCount: 3,
    toggleAsset: vi.fn(),
    selectAll: vi.fn(),
    deselectAll: vi.fn(),
    isSelected: () => false,
    refresh: vi.fn(),
    deleteAssets,
    exportAssets: vi.fn(),
  }),
}));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: () => true }) }));
vi.mock('@/context/ViewerContext', () => ({ useViewer: () => ({ selectEntity: vi.fn() }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ success: toastSuccess, error: toastError }) }));
vi.mock('@/hooks/useEntityDependencies', () => ({
  useEntityDependencies: () => ({ checkDependenciesBatch: vi.fn(async () => new Map()), shouldBlockDeletion: () => false, isChecking: false }),
}));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => (params ? `${key} ${JSON.stringify(params)}` : key) }),
}));

import { AssetManagerGrid } from '../AssetManagerGrid';
import { AssetDeletionError } from '@/hooks/useAssets';

const confirmDeletionOf = async (name: string) => {
  render(<AssetManagerGrid showCategoryNav={false} />);
  fireEvent.contextMenu(screen.getByText(name));
  const entries = screen.getAllByText('entities.assets.delete');
  fireEvent.click(entries[entries.length - 1]);
  const word = await screen.findByPlaceholderText('delete_dialog.confirm_word');
  fireEvent.change(word, { target: { value: 'delete_dialog.confirm_word' } });
  fireEvent.click(screen.getByText('delete'));
  await waitFor(() => expect(deleteAssets).toHaveBeenCalledWith([crop.id]));
};

describe('AssetManagerGrid deletion', () => {
  beforeEach(() => { deleteAssets.mockReset(); toastSuccess.mockReset(); toastError.mockReset(); });

  it('does not say deleted when the server refused: it says how many and why, and frees the dialog', async () => {
    deleteAssets.mockRejectedValue(new AssetDeletionError(1, [{ id: crop.id, reason: 'not_allowed' }]));
    await confirmDeletionOf('Wheat');

    await waitFor(() => expect(toastError).toHaveBeenCalledWith(
      'entities.assets.delete_incomplete {"deleted":1,"failed":1} entities.assets.delete_not_allowed'));
    expect(toastSuccess).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByPlaceholderText('delete_dialog.confirm_word')).toBeNull());
  });

  it('gives the general reason for any other failure, never the text of the error', async () => {
    deleteAssets.mockRejectedValue(new AssetDeletionError(0, [{ id: crop.id, reason: 'unavailable' }]));
    await confirmDeletionOf('Wheat');

    await waitFor(() => expect(toastError).toHaveBeenCalledWith(
      'entities.assets.delete_incomplete {"deleted":0,"failed":1} failure.unavailable'));
    expect(toastSuccess).not.toHaveBeenCalled();
  });

  it('says deleted when everything was', async () => {
    deleteAssets.mockResolvedValue(undefined);
    await confirmDeletionOf('Wheat');

    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith('entities.assets.delete_success {"count":1}'));
    expect(toastError).not.toHaveBeenCalled();
  });
});
