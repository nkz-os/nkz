// =============================================================================
// Asset Manager Grid - Professional Asset Management Interface
// =============================================================================
// Full-featured asset grid with filtering, sorting, selection, bulk actions,
// hierarchical tree view, and FIWARE relationship management.
// Designed for integration with UnifiedViewer's slot system.

import React, { useState, useCallback, useMemo, useRef, useEffect } from 'react';
import ReactDOM from 'react-dom';
import {
/* eslint-disable @typescript-eslint/no-explicit-any */
  Search,
  RefreshCw,
  Download,
  Trash2,
  ChevronDown,
  ChevronUp,
  MapPin,
  CheckSquare,
  Square,
  Minus,
  Eye,
  Copy,
  X,
  Loader2,
  AlertCircle,
  SlidersHorizontal,
  LayoutGrid,
  List,
  Plus,
  FolderTree,
  Link2,
} from 'lucide-react';
import { AssetDeletionError, useAssets } from '@/hooks/useAssets';
import { useViewer } from '@/context/ViewerContext';
import {
  UnifiedAsset,
  AssetCategory,
  SortField,
  CATEGORY_REGISTRY,
  assetTypeLabel,
} from '@/types/assets';
import { AssetFiltersPanel } from './AssetFiltersPanel';
import { AssetRow } from './AssetRow';
import { AssetCategoryNav } from './AssetCategoryNav';
import { AssetTreeView } from './AssetTreeView';
import { AssetRelationshipModal } from './AssetRelationshipModal';
import { DeleteConfirmationModal } from './DeleteConfirmationModal';
import { useEntityDependencies } from '@/hooks/useEntityDependencies';
import { useToastContext } from '@/context/ToastContext';
import { useI18n } from '@/context/I18nContext';
import { Button, Input } from '@nekazari/ui-kit';
// =============================================================================
// Types
// =============================================================================

export interface AssetManagerGridProps {
  /** Callback when add button is clicked */
  onAddEntity?: () => void;
  /** Initial category filter */
  initialCategory?: AssetCategory | null;
  /** Show category navigation */
  showCategoryNav?: boolean;
  /** Compact mode for smaller panels */
  compact?: boolean;
  /** Custom class name */
  className?: string;
}

type ViewMode = 'list' | 'grid' | 'tree';

// =============================================================================
// Component
// =============================================================================

export const AssetManagerGrid: React.FC<AssetManagerGridProps> = ({
  onAddEntity,
  initialCategory = null,
  showCategoryNav = true,
  compact = false,
  className = '',
}) => {
  const { t } = useI18n();

  // Hooks
  const {
    assets,
    filteredAssets,
    selectedAssets,
    isLoading,
    isRefreshing,
    error,
    incomplete,
    filters,
    setFilters,
    resetFilters,
    sort,
    setSort,
    countsByCategory,
    countsByType,
    totalCount,
    filteredCount,
    toggleAsset,
    selectAll,
    deselectAll,
    isSelected,
    refresh,
    deleteAssets,
    exportAssets,
  } = useAssets({
    autoFetch: true,
    initialFilters: initialCategory ? { categories: [initialCategory] } : undefined,
  });

  const { selectEntity } = useViewer();
  const { success: toastSuccess, error: toastError } = useToastContext();
  const { checkDependenciesBatch, shouldBlockDeletion, isChecking: isCheckingDependencies } = useEntityDependencies();

  // Local state
  const [viewMode, setViewMode] = useState<ViewMode>('tree');
  const [showFilters, setShowFilters] = useState(false);
  const [activeCategory, setActiveCategory] = useState<AssetCategory | null>(initialCategory);
  const [contextMenu, setContextMenu] = useState<{
    asset: UnifiedAsset;
    x: number;
    y: number;
  } | null>(null);
  const [relationshipModal, setRelationshipModal] = useState<UnifiedAsset | null>(null);
  const [deleteModal, setDeleteModal] = useState<{
    entities: UnifiedAsset[];
    dependencies: any[];
    isBlocked: boolean;
  } | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);

  // Get potential parents (parcels; assignment writes hasAgriParcel)
  const potentialParents = useMemo(() => {
    // The parcels category also holds zones, soils and farms; only parcels can be parents.
    return assets.filter(a => a.type === 'AgriParcel');
  }, [assets]);

  const solarParks = useMemo(() => assets.filter(a => a.type === 'GreenEnergyGenerator' || a.type === 'AgriSolarPark'), [assets]);

  // Close context menu on click outside
  useEffect(() => {
    const handleClickOutside = () => setContextMenu(null);
    document.addEventListener('click', handleClickOutside);
    return () => document.removeEventListener('click', handleClickOutside);
  }, []);

  // ==========================================================================
  // Handlers
  // ==========================================================================

  const handleCategoryChange = useCallback((category: AssetCategory | null) => {
    setActiveCategory(category);
    setFilters({ categories: category ? [category] : [] });
  }, [setFilters]);

  const handleSearch = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    setFilters({ search: e.target.value });
  }, [setFilters]);

  const handleSortChange = useCallback((field: SortField) => {
    setSort({
      field,
      direction: sort.field === field && sort.direction === 'asc' ? 'desc' : 'asc',
    });
  }, [sort, setSort]);

  const handleRowClick = useCallback((asset: UnifiedAsset) => {
    selectEntity(asset.id, asset.type, { cameraFrame: true });
  }, [selectEntity]);

  const handleContextMenu = useCallback((e: React.MouseEvent, asset: UnifiedAsset) => {
    e.preventDefault();
    setContextMenu({
      asset,
      x: e.clientX,
      y: e.clientY,
    });
  }, []);

  const handleBulkDelete = useCallback(async () => {
    const ids = Array.from(selectedAssets);
    if (ids.length === 0) return;

    const entitiesToDelete = assets.filter(a => ids.includes(a.id));
    if (entitiesToDelete.length === 0) return;

    // Check dependencies
    const dependencies = await checkDependenciesBatch(entitiesToDelete);
    const isBlocked = shouldBlockDeletion(dependencies);

    setDeleteModal({
      entities: entitiesToDelete,
      dependencies,
      isBlocked,
    });
  }, [selectedAssets, assets, checkDependenciesBatch, shouldBlockDeletion]);

  const handleDeleteConfirm = useCallback(async () => {
    if (!deleteModal) return;

    const ids = deleteModal.entities.map(e => e.id);

    try {
      await deleteAssets(ids);
      toastSuccess(t('entities.assets.delete_success', { count: deleteModal.entities.length }));
      setDeleteModal(null);
      deselectAll();
    } catch (err: unknown) {
      if (err instanceof AssetDeletionError) {
        // One reason when every failure shares it; what was not deleted stays listed and selected.
        const reasons = new Set(err.failed.map(f => f.reason));
        const reason = reasons.size === 1 ? err.failed[0].reason : 'unknown';
        const counts = t('entities.assets.delete_incomplete', { deleted: err.deleted, failed: err.failed.length });
        toastError(`${counts} ${reason === 'not_allowed' ? t('entities.assets.delete_not_allowed') : t(`failure.${reason}`)}`);
      } else {
        toastError(t('entities.assets.delete_error'));
      }
      // The dialog listed what was asked for, which no longer holds: close it.
      setDeleteModal(null);
    }
  }, [deleteModal, deleteAssets, toastSuccess, toastError, deselectAll, t]);

  const handleSingleDelete = useCallback(async (entity: UnifiedAsset) => {
    // Check dependencies
    const dependencies = await checkDependenciesBatch([entity]);
    const isBlocked = shouldBlockDeletion(dependencies);

    setDeleteModal({
      entities: [entity],
      dependencies,
      isBlocked,
    });
  }, [checkDependenciesBatch, shouldBlockDeletion]);

  const handleBulkExport = useCallback((format: 'json' | 'csv') => {
    const ids = Array.from(selectedAssets);
    exportAssets(ids, format);
  }, [selectedAssets, exportAssets]);

  const handleAssignParent = useCallback((asset: UnifiedAsset) => {
    setRelationshipModal(asset);
    setContextMenu(null);
  }, []);

  // Checkbox header state
  const allSelected = filteredAssets.length > 0 &&
    filteredAssets.every(a => selectedAssets.has(a.id));
  const someSelected = filteredAssets.some(a => selectedAssets.has(a.id)) && !allSelected;

  const handleSelectAllToggle = useCallback(() => {
    if (allSelected) {
      deselectAll();
    } else {
      selectAll();
    }
  }, [allSelected, selectAll, deselectAll]);

  // ==========================================================================
  // Render Helpers
  // ==========================================================================

  const renderSortIcon = (field: SortField) => {
    if (sort.field !== field) return null;
    return sort.direction === 'asc'
      ? <ChevronUp className="w-3 h-3" />
      : <ChevronDown className="w-3 h-3" />;
  };

  const renderCheckbox = () => {
    if (allSelected) {
      return <CheckSquare className="w-4 h-4 text-nkz-info" />;
    }
    if (someSelected) {
      return <Minus className="w-4 h-4 text-nkz-info" />;
    }
    return <Square className="w-4 h-4 text-nkz-text-muted" />;
  };

  // ==========================================================================
  // Main Render
  // ==========================================================================

  return (
    <div ref={containerRef} className={`flex flex-col h-full ${className}`}>
      {/* Header */}
      <div className="flex-shrink-0 px-4 py-3 border-b border-nkz-border bg-transparent">
        {/* The panel is narrower than the row: the actions go below the title instead of being cut. */}
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
          {/* Title & Count */}
          <div className="flex items-center gap-2">
            <h2 className="font-semibold text-nkz-text-primary">{t('entities.assets.title')}</h2>
            <span className="text-xs px-2 py-0.5 rounded-full bg-nkz-surface-sunken text-nkz-text-secondary">
              {filteredCount === totalCount
                ? totalCount
                : `${filteredCount} / ${totalCount}`}
            </span>
          </div>

          {/* Actions */}
          <div className="flex items-center gap-1">
            <Button variant="ghost"
              onClick={() => refresh()}
              disabled={isRefreshing}
              className="p-1.5 rounded-lg hover:bg-nkz-surface-sunken text-nkz-text-secondary hover:text-nkz-text-primary transition-colors"
              title={t('entities.assets.refresh')}
            >
              <RefreshCw className={`w-4 h-4 ${isRefreshing ? 'animate-spin' : ''}`} />
            </Button>

            <Button variant="ghost"
              onClick={() => setShowFilters(!showFilters)}
              className={`p-1.5 rounded-lg transition-colors ${showFilters || Object.values(filters).some(v =>
                Array.isArray(v) ? v.length > 0 : v !== '' && v !== null
              )
                ? 'bg-nkz-info-soft text-nkz-info-strong'
                : 'hover:bg-nkz-surface-sunken text-nkz-text-secondary hover:text-nkz-text-primary'
                }`}
              title={t('entities.assets.filters')}
            >
              <SlidersHorizontal className="w-4 h-4" />
            </Button>

            <div className="w-px h-4 bg-nkz-border mx-1" />

            {/* View Mode Toggles */}
            <Button variant="ghost"
              onClick={() => setViewMode('list')}
              className={`p-1.5 rounded-lg transition-colors ${viewMode === 'list'
                ? 'bg-nkz-border text-nkz-text-primary'
                : 'hover:bg-nkz-surface-sunken text-nkz-text-secondary hover:text-nkz-text-primary'
                }`}
              title={t('entities.assets.view_list')}
            >
              <List className="w-4 h-4" />
            </Button>

            <Button variant="ghost"
              onClick={() => setViewMode('tree')}
              className={`p-1.5 rounded-lg transition-colors ${viewMode === 'tree'
                ? 'bg-emerald-100 text-emerald-700'
                : 'hover:bg-nkz-surface-sunken text-nkz-text-secondary hover:text-nkz-text-primary'
                }`}
              title={t('entities.assets.view_tree')}
            >
              <FolderTree className="w-4 h-4" />
            </Button>

            <Button variant="ghost"
              onClick={() => setViewMode('grid')}
              className={`p-1.5 rounded-lg transition-colors ${viewMode === 'grid'
                ? 'bg-nkz-border text-nkz-text-primary'
                : 'hover:bg-nkz-surface-sunken text-nkz-text-secondary hover:text-nkz-text-primary'
                }`}
              title={t('entities.assets.view_grid')}
            >
              <LayoutGrid className="w-4 h-4" />
            </Button>

            {onAddEntity && (
              <>
                <div className="w-px h-4 bg-nkz-border mx-1" />
                <Button
                  onClick={onAddEntity}
                  className="flex items-center gap-1 px-2 py-1.5 rounded-lg bg-nkz-accent-base text-nkz-text-on-accent hover:bg-nkz-accent-strong transition-colors text-sm font-medium"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span className="hidden sm:inline">{t('entities.assets.add')}</span>
                </Button>
              </>
            )}
          </div>
        </div>

        {/* Search Bar */}
        <div className="mt-3 relative">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-nkz-text-muted" />
          <Input
            type="text"
            placeholder={t('entities.assets.search_placeholder')}
            value={filters.search}
            onChange={handleSearch}
            className="w-full pl-9 pr-8 py-2 text-sm border border-nkz-border rounded-lg bg-transparent text-nkz-text-primary placeholder:text-nkz-text-muted focus:outline-none focus:ring-2 focus:ring-nkz-accent-base focus:border-nkz-accent-base"
          />
          {filters.search && (
            <Button variant="ghost"
              onClick={() => setFilters({ search: '' })}
              className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-full hover:bg-nkz-surface-sunken"
            >
              <X className="w-3 h-3 text-nkz-text-muted" />
            </Button>
          )}
        </div>
      </div>

      {/* Category Navigation (hidden in tree view) */}
      {showCategoryNav && viewMode !== 'tree' && (
        <AssetCategoryNav
          activeCategory={activeCategory}
          countsByCategory={countsByCategory}
          onCategoryChange={handleCategoryChange}
          compact={compact}
        />
      )}

      {/* Filters Panel */}
      {showFilters && (
        <AssetFiltersPanel
          filters={filters}
          countsByType={countsByType}
          onFiltersChange={setFilters}
          onReset={resetFilters}
          onClose={() => setShowFilters(false)}
        />
      )}

      {/* Bulk Actions Bar */}
      {selectedAssets.size > 0 && (
        <div className="flex-shrink-0 px-4 py-2 bg-nkz-info-soft border-b border-nkz-info/30 flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm text-blue-800">
            <CheckSquare className="w-4 h-4" />
            <span className="font-medium">{t('entities.assets.selected_count', { count: selectedAssets.size })}</span>
            <Button variant="ghost"
              onClick={deselectAll}
              className="text-nkz-info hover:text-nkz-info-strong hover:underline"
            >
              {t('entities.assets.deselect')}
            </Button>
          </div>

          <div className="flex items-center gap-2">
            <Button
              onClick={() => handleBulkExport('csv')}
              className="flex items-center gap-1 px-2 py-1 text-xs font-medium text-nkz-text-secondary bg-nkz-surface rounded border border-nkz-border hover:bg-nkz-surface-sunken"
            >
              <Download className="w-3 h-3" />
              {t('entities.assets.export_csv')}
            </Button>
            <Button
              onClick={() => handleBulkExport('json')}
              className="flex items-center gap-1 px-2 py-1 text-xs font-medium text-nkz-text-secondary bg-nkz-surface rounded border border-nkz-border hover:bg-nkz-surface-sunken"
            >
              <Download className="w-3 h-3" />
              {t('entities.assets.export_json')}
            </Button>
            <Button
              onClick={handleBulkDelete}
              className="flex items-center gap-1 px-2 py-1 text-xs font-medium text-nkz-danger-strong bg-nkz-surface rounded border border-nkz-danger/30 hover:bg-nkz-danger-soft"
            >
              <Trash2 className="w-3 h-3" />
              {t('entities.assets.delete')}
            </Button>
          </div>
        </div>
      )}

      {/* Content */}
      <div className="flex-1 overflow-hidden flex flex-col">
        {/* Some reads failed: what is listed is not everything */}
        {!isLoading && !error && incomplete && (
          <div role="alert" className="flex items-center gap-2 px-4 py-2 bg-nkz-warning-soft text-sm text-nkz-warning-strong border-b border-nkz-border">
            <AlertCircle className="w-4 h-4 flex-shrink-0" />
            <span className="flex-1">{t('entities.assets.load_incomplete')}</span>
            <Button variant="ghost" onClick={() => refresh()} className="text-sm underline">
              {t('entities.assets.retry')}
            </Button>
          </div>
        )}

        {/* Loading State */}
        {isLoading && (
          <div className="flex items-center justify-center h-full">
            <div className="flex flex-col items-center gap-3">
              <Loader2 className="w-8 h-8 text-blue-500 animate-spin" />
              <p className="text-sm text-nkz-text-secondary">{t('entities.assets.loading')}</p>
            </div>
          </div>
        )}

        {/* Error State */}
        {!isLoading && error && (
          <div className="flex items-center justify-center h-full">
            <div className="flex flex-col items-center gap-3 text-center px-4">
              <AlertCircle className="w-10 h-10 text-red-400" />
              <p className="text-sm text-nkz-text-secondary">{error}</p>
              <Button variant="ghost"
                onClick={() => refresh()}
                className="text-sm text-nkz-info hover:text-nkz-info-strong hover:underline"
              >
                {t('entities.assets.retry')}
              </Button>
            </div>
          </div>
        )}

        {/* Empty State */}
        {!isLoading && !error && filteredAssets.length === 0 && (
          <div className="flex items-center justify-center h-full">
            <div className="flex flex-col items-center gap-3 text-center px-4">
              <div className="w-16 h-16 rounded-full bg-nkz-surface-sunken flex items-center justify-center">
                <Search className="w-8 h-8 text-nkz-text-muted" />
              </div>
              <p className="text-sm text-nkz-text-secondary">
                {filters.search || filters.categories.length > 0
                  ? t('entities.assets.no_assets_filtered')
                  : t('entities.assets.no_assets')}
              </p>
              {(filters.search || filters.categories.length > 0) && (
                <Button variant="ghost"
                  onClick={resetFilters}
                  className="text-sm text-nkz-info hover:text-nkz-info-strong hover:underline"
                >
                  {t('entities.assets.clear_filters')}
                </Button>
              )}
              {onAddEntity && !filters.search && filters.categories.length === 0 && (
                <Button
                  onClick={onAddEntity}
                  className="flex items-center gap-1 px-3 py-1.5 text-sm font-medium text-nkz-text-on-accent bg-nkz-accent-base rounded-lg hover:bg-nkz-accent-strong"
                >
                  <Plus className="w-4 h-4" />
                  {t('entities.assets.create_first')}
                </Button>
              )}
            </div>
          </div>
        )}

        {/* Tree View */}
        {!isLoading && !error && filteredAssets.length > 0 && viewMode === 'tree' && (
          <AssetTreeView
            assets={filteredAssets}
            selectedAssets={selectedAssets}
            onToggleSelect={toggleAsset}
            onAssetClick={handleRowClick}
            onContextMenu={handleContextMenu}
            onAssignParent={handleAssignParent}
          />
        )}

        {/* List View */}
        {!isLoading && !error && filteredAssets.length > 0 && viewMode === 'list' && (
          <div className="h-full overflow-x-auto overflow-y-auto">
            {/* Table Container with min-width to enable horizontal scroll */}
            <div className="min-w-[600px]">
              {/* Table Header */}
              <div className="sticky top-0 z-10 flex items-center gap-2 px-4 py-2 bg-nkz-surface-sunken border-b border-nkz-border text-xs font-medium text-nkz-text-secondary uppercase tracking-wider">
                <Button
                  onClick={handleSelectAllToggle}
                  className="flex-shrink-0 p-1 rounded hover:bg-nkz-border"
                >
                  {renderCheckbox()}
                </Button>

                <Button variant="ghost"
                  onClick={() => handleSortChange('name')}
                  className="flex-1 min-w-[180px] flex items-center gap-1 hover:text-nkz-text-primary text-left"
                >
                  {t('entities.assets.column_name')} {renderSortIcon('name')}
                </Button>

                <Button variant="ghost"
                  onClick={() => handleSortChange('type')}
                  className="w-28 flex-shrink-0 flex items-center gap-1 hover:text-nkz-text-primary"
                >
                  {t('entities.assets.column_type')} {renderSortIcon('type')}
                </Button>

                <Button variant="ghost"
                  onClick={() => handleSortChange('status')}
                  className="w-24 flex-shrink-0 flex items-center gap-1 hover:text-nkz-text-primary"
                >
                  {t('entities.assets.column_status')} {renderSortIcon('status')}
                </Button>

                {!compact && (
                  <Button variant="ghost"
                    onClick={() => handleSortChange('municipality')}
                    className="w-32 flex-shrink-0 flex items-center gap-1 hover:text-nkz-text-primary hidden md:flex"
                  >
                    {t('entities.assets.column_location')} {renderSortIcon('municipality')}
                  </Button>
                )}

                <div className="w-8 flex-shrink-0" />
              </div>

              {/* Table Body */}
              <div className="divide-y divide-nkz-border">
                {filteredAssets.map(asset => (
                  <AssetRow
                    key={asset.id}
                    asset={asset}
                    isSelected={isSelected(asset.id)}
                    onSelect={() => toggleAsset(asset.id)}
                    onClick={() => handleRowClick(asset)}
                    onContextMenu={(e) => handleContextMenu(e, asset)}
                    compact={compact}
                  />
                ))}
              </div>
            </div>
          </div>
        )}

        {/* Grid View */}
        {!isLoading && !error && filteredAssets.length > 0 && viewMode === 'grid' && (
          <div className="h-full overflow-auto p-4">
            {/* Two columns: the grid lives in the viewer's side panel, whose width does not follow the window. */}
            <div className="grid grid-cols-2 gap-3">
              {filteredAssets.map(asset => (
                <AssetGridCard
                  key={asset.id}
                  asset={asset}
                  isSelected={isSelected(asset.id)}
                  onSelect={() => toggleAsset(asset.id)}
                  onClick={() => handleRowClick(asset)}
                  onContextMenu={(e) => handleContextMenu(e, asset)}
                />
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Context Menu */}
      {contextMenu && (
        <AssetContextMenu
          asset={contextMenu.asset}
          x={contextMenu.x}
          y={contextMenu.y}
          canAssignParent={contextMenu.asset.category !== 'parcels'}
          onClose={() => setContextMenu(null)}
          onView={() => {
            handleRowClick(contextMenu.asset);
            setContextMenu(null);
          }}
          onAssignParent={() => handleAssignParent(contextMenu.asset)}
          onDelete={() => {
            handleSingleDelete(contextMenu.asset);
            setContextMenu(null);
          }}
        />
      )}

      {/* Relationship Modal */}
      {relationshipModal && (
        <AssetRelationshipModal
          asset={relationshipModal}
          potentialParents={potentialParents}
          solarParks={solarParks}
          onClose={() => setRelationshipModal(null)}
          onSuccess={() => refresh()}
        />
      )}

      {/* Delete Confirmation Modal */}
      {deleteModal && (
        <DeleteConfirmationModal
          entities={deleteModal.entities}
          dependencies={deleteModal.dependencies}
          isBlockedByDependencies={deleteModal.isBlocked}
          isCheckingDependencies={isCheckingDependencies}
          isOpen={!!deleteModal}
          onConfirm={handleDeleteConfirm}
          onCancel={() => setDeleteModal(null)}
        />
      )}
    </div>
  );
};

// =============================================================================
// Grid Card Component
// =============================================================================

interface AssetGridCardProps {
  asset: UnifiedAsset;
  isSelected: boolean;
  onSelect: () => void;
  onClick: () => void;
  onContextMenu: (e: React.MouseEvent) => void;
}

const AssetGridCard: React.FC<AssetGridCardProps> = ({
  asset,
  isSelected,
  onSelect,
  onClick,
  onContextMenu,
}) => {
  const { t } = useI18n();
  const categoryInfo = CATEGORY_REGISTRY[asset.category];

  return (
    <div
      className={`relative p-3 rounded-xl border transition-all cursor-pointer ${isSelected
        ? 'border-nkz-info bg-nkz-info-soft ring-2 ring-nkz-info/20'
        : 'border-nkz-border bg-nkz-surface hover:border-slate-300 hover:shadow-md'
        }`}
      onClick={onClick}
      onContextMenu={onContextMenu}
    >
      {/* Checkbox */}
      <Button variant="ghost"
        onClick={((e: any) => {
          e.stopPropagation();
          onSelect();
        }) as any}
        className="absolute top-2 right-2 p-1 rounded hover:bg-nkz-surface-sunken"
      >
        {isSelected
          ? <CheckSquare className="w-4 h-4 text-nkz-info" />
          : <Square className="w-4 h-4 text-nkz-border-strong" />
        }
      </Button>

      {/* Icon */}
      <div
        className={`w-10 h-10 rounded-lg flex items-center justify-center mb-2`}
        style={{ backgroundColor: `var(--color-${categoryInfo?.color || 'slate'}-100, #f1f5f9)` }}
      >
        {asset.hasLocation && <MapPin className={`w-5 h-5 text-${categoryInfo?.color || 'slate'}-600`} />}
      </div>

      {/* Name */}
      <h3 className="font-medium text-sm text-nkz-text-primary truncate">
        {asset.name}
      </h3>

      {/* Type */}
      <p className="text-xs text-nkz-text-muted truncate mt-0.5">
        {assetTypeLabel(asset.type, t)}
      </p>

      {/* Status */}
      <div className="flex items-center gap-1 mt-2">
        <span className={`w-1.5 h-1.5 rounded-full ${asset.status === 'active' ? 'bg-nkz-success' :
          asset.status === 'inactive' ? 'bg-slate-400' :
            asset.status === 'error' ? 'bg-nkz-danger' :
              asset.status === 'maintenance' ? 'bg-amber-500' :
                'bg-slate-300'
          }`} />
        <span className="text-xs text-nkz-text-muted capitalize">
          {asset.statusLabel || t(`entities.status.${asset.status}`, { defaultValue: asset.status })}
        </span>
      </div>
    </div>
  );
};

// =============================================================================
// Context Menu Component
// =============================================================================

interface AssetContextMenuProps {
  asset: UnifiedAsset;
  x: number;
  y: number;
  canAssignParent: boolean;
  onClose: () => void;
  onView: () => void;
  onAssignParent: () => void;
  onDelete: () => void;
}

const AssetContextMenu: React.FC<AssetContextMenuProps> = ({
  asset,
  x,
  y,
  canAssignParent,
  onClose,
  onView,
  onAssignParent,
  onDelete,
}) => {
  const { t } = useI18n();

  return ReactDOM.createPortal(
    <div
      className="fixed z-[9999] min-w-[180px] bg-nkz-surface rounded-lg shadow-xl border border-nkz-border py-1 text-sm"
      style={{ left: x, top: y }}
      onClick={(e) => e.stopPropagation()}
    >
      <Button variant="ghost"
        onClick={onView}
        className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-nkz-surface-sunken text-nkz-text-secondary"
      >
        <Eye className="w-4 h-4" />
        {t('entities.assets.menu.view_on_map')}
      </Button>

      {canAssignParent && (
        <Button variant="ghost"
          onClick={onAssignParent}
          className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-nkz-surface-sunken text-nkz-text-secondary"
        >
          <Link2 className="w-4 h-4" />
          {t('entities.assets.assign.title')}…
        </Button>
      )}

      <Button variant="ghost"
        onClick={() => {
          navigator.clipboard.writeText(asset.id);
          onClose();
        }}
        className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-nkz-surface-sunken text-nkz-text-secondary"
      >
        <Copy className="w-4 h-4" />
        {t('entities.assets.menu.copy_id')}
      </Button>

      <div className="border-t border-nkz-border my-1" />

      <Button variant="ghost"
        onClick={onDelete}
        className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-nkz-danger-soft text-nkz-danger-strong"
      >
        <Trash2 className="w-4 h-4" />
        {t('entities.assets.delete')}
      </Button>
    </div>,
    document.body
  );
};

export default AssetManagerGrid;
