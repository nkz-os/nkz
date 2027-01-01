// =============================================================================
// useAssets Hook - Unified Asset Management
// =============================================================================
// Provides centralized state management for all assets in the platform.

import { useAssetListMemory } from './assetListMemory';
import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { logger } from '@/utils/logger';
import api from '@/services/api';
import { isGatewayDevice } from '@/utils/deviceIds';
import { parcelApi } from '@/services/parcelApi';
import { failureMessage, failureReason, isUnknownTenantAnswer, type FailureReason } from '@/utils/requestFailure';
import { useToastContext } from '@/context/ToastContext';
import {
  UnifiedAsset,
  AssetFilters,
  SortConfig,
  AssetCategory,
  normalizeToAsset,
  filterAssets,
  sortAssets,
  DEFAULT_FILTERS,
} from '@/types/assets';

// =============================================================================
// Types
// =============================================================================

export interface UseAssetsOptions {
  /** Auto-fetch on mount */
  autoFetch?: boolean;
  /** Polling interval in ms (0 = disabled) */
  pollingInterval?: number;
  /** Initial filters */
  initialFilters?: Partial<AssetFilters>;
  /** Initial sort */
  initialSort?: SortConfig;
}

/** Some of the assets asked to be deleted were not: how many were, and which were not and why. */
export class AssetDeletionError extends Error {
  constructor(readonly deleted: number, readonly failed: { id: string; reason: FailureReason }[]) {
    super(`${failed.length} of ${deleted + failed.length} assets were not deleted`);
    this.name = 'AssetDeletionError';
  }
}

export interface UseAssetsReturn {
  // Data
  assets: UnifiedAsset[];
  filteredAssets: UnifiedAsset[];
  selectedAssets: Set<string>;
  
  // Loading states
  isLoading: boolean;
  isRefreshing: boolean;
  error: string | null;
  /** Some reads failed: the list holds what answered, plus the last good read of what did not. */
  incomplete: boolean;
  
  // Counts by category/type
  countsByCategory: Record<AssetCategory, number>;
  countsByType: Record<string, number>;
  totalCount: number;
  filteredCount: number;
  
  // Filters
  filters: AssetFilters;
  setFilters: (filters: Partial<AssetFilters>) => void;
  resetFilters: () => void;
  
  // Sorting
  sort: SortConfig;
  setSort: (sort: SortConfig) => void;
  
  // Selection
  selectAsset: (id: string) => void;
  deselectAsset: (id: string) => void;
  toggleAsset: (id: string) => void;
  selectAll: () => void;
  deselectAll: () => void;
  isSelected: (id: string) => boolean;
  
  // Actions
  refresh: () => Promise<void>;
  deleteAssets: (ids: string[]) => Promise<void>;
  exportAssets: (ids: string[], format: 'json' | 'csv') => void;
  
  // Utilities
  getAssetById: (id: string) => UnifiedAsset | undefined;
  getAssetsByType: (type: string) => UnifiedAsset[];
  getAssetsByCategory: (category: AssetCategory) => UnifiedAsset[];
}

// =============================================================================
// Hook Implementation
// =============================================================================

/**
 * Every read the asset list is made of, in the order its results are merged
 * (robots before machines: a robot machine comes with both). Each one throws
 * when it cannot be read.
 */
const ASSET_SOURCES: Array<[string, () => Promise<any[]>]> = [
  ['AgriParcel', () => parcelApi.listParcels()],
  ['AutonomousMobileRobot', () => api.listRobots()],
  ['AgriSensor', () => api.getSDMEntityInstances('AgriSensor')],
  ['ManufacturingMachine', () => api.getSDMEntityInstances('ManufacturingMachine')],
  ['LivestockAnimal', () => api.getSDMEntityInstances('LivestockAnimal')],
  ['WeatherObserved', () => api.listWeatherStations()],
  ['AgriCrop', () => api.getSDMEntityInstances('AgriCrop')],
  ['AgriBuilding', () => api.getSDMEntityInstances('AgriBuilding')],
  ['Device', () => api.getSDMEntityInstances('Device')],
  ['WaterSource', () => api.getSDMEntityInstances('WaterSource')],
  ['Well', () => api.getSDMEntityInstances('Well')],
  ['OliveTree', () => api.getSDMEntityInstances('OliveTree')],
  ['AgriTree', () => api.getSDMEntityInstances('AgriTree')],
  ['FruitTree', () => api.getSDMEntityInstances('FruitTree')],
  ['Vine', () => api.getSDMEntityInstances('Vine')],
  ['AgriPlant', () => api.getSDMEntityInstances('AgriPlant')],
  ['AgriEnergyTracker', () => api.getSDMEntityInstances('AgriEnergyTracker')],
  ['PhotovoltaicInstallation', () => api.getSDMEntityInstances('PhotovoltaicInstallation')],
  ['AgriSolarPark', () => api.getSDMEntityInstances('AgriSolarPark')],
  ['AgriParcelZone', () => api.getSDMEntityInstances('AgriParcelZone')],
  ['AgriSoil', () => api.getSDMEntityInstances('AgriSoil')],
  ['AgriSoilExtended', () => api.getSDMEntityInstances('AgriSoilExtended')],
  ['AgriFarm', () => api.getSDMEntityInstances('AgriFarm')],
  ['AgriGreenhouse', () => api.getSDMEntityInstances('AgriGreenhouse')],
  ['Building', () => api.getSDMEntityInstances('Building')],
  ['Animal', () => api.getSDMEntityInstances('Animal')],
  ['Tank', () => api.getSDMEntityInstances('Tank')],
  ['StorageBatteryDevice', () => api.getSDMEntityInstances('StorageBatteryDevice')],
  ['SolarTracker', () => api.getSDMEntityInstances('SolarTracker')],
  ['PhotovoltaicDevice', () => api.getSDMEntityInstances('PhotovoltaicDevice')],
  ['GreenEnergyGenerator', () => api.getSDMEntityInstances('GreenEnergyGenerator')],
];

export function useAssets(options: UseAssetsOptions = {}): UseAssetsReturn {
  const {
    autoFetch = true,
    pollingInterval = 0,
    initialFilters = {},
    initialSort = { field: 'name', direction: 'asc' },
  } = options;
  
  // What this visit to the map already loaded, if anything (see assetListMemory).
  const memory = useAssetListMemory();
  const memoryRef = useRef(memory);
  memoryRef.current = memory;
  const kept = useRef(memory?.recall() ?? null).current;

  // State
  const [assets, setAssets] = useState<UnifiedAsset[]>(kept?.assets ?? []);
  const [selectedAssets, setSelectedAssets] = useState<Set<string>>(new Set());
  const [isLoading, setIsLoading] = useState(!kept);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [incomplete, setIncomplete] = useState(false);
  /** What each source gave the last time it answered. */
  const lastGood = useRef(new Map<string, UnifiedAsset[]>(kept?.lastGood ?? []));
  /** Whose list the last load was started for (see assetListMemory). */
  const loadingFor = useRef<number | undefined>(undefined);
  const loadCount = useRef(0);
  const [filters, setFiltersState] = useState<AssetFilters>({
    ...DEFAULT_FILTERS,
    ...initialFilters,
  });
  const [sort, setSort] = useState<SortConfig>(initialSort);

  const { t } = useTranslation();
  const toast = useToastContext();

  // ==========================================================================
  // Fetch Logic
  // ==========================================================================
  
  const fetchAssets = useCallback(async (isRefresh = false) => {
    if (isRefresh) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    setError(null);
    const ticket = memoryRef.current?.begin();
    const load = ++loadCount.current;
    loadingFor.current = ticket?.owner;
    
    // Each read is judged on its own: a failed one is never an empty one.
    const results = await Promise.allSettled(ASSET_SOURCES.map(([, read]) => read().catch((err: unknown) => {
      // The broker holding nothing for the tenant yet is a real "none".
      if (isUnknownTenantAnswer(err)) return [];
      throw err;
    })));
    // A newer load was started since: only the last one asked may say what is listed.
    if (load !== loadCount.current) return;
    // The list changed hands while this load was on its way: its answer is nobody's here.
    if (ticket && !memoryRef.current?.belongs(ticket)) return;
    const failed = results.flatMap((result, index) => (result.status === 'rejected' ? [ASSET_SOURCES[index][0]] : []));

    if (failed.length === results.length) {
      const reason = (results[0] as PromiseRejectedResult).reason;
      logger.error('[useAssets] No asset read answered:', failureReason(reason));
      if (lastGood.current.size > 0) {
        // A refresh that got no answer says nothing about what was listed: it stays, marked as not current.
        setIncomplete(true);
      } else {
        setIncomplete(false);
        setError(failureMessage(t, reason, t('entities.assets.load_error')));
      }
      setIsLoading(false);
      setIsRefreshing(false);
      return;
    }

    const allAssets: UnifiedAsset[] = [];
    results.forEach((result, index) => {
      const type = ASSET_SOURCES[index][0];
      if (result.status === 'rejected') {
        // Keep what the last good read of this source gave: a read that failed says nothing about it.
        (lastGood.current.get(type) ?? []).forEach((asset) => {
          if (!allAssets.some((a) => a.id === asset.id)) allAssets.push(asset);
        });
        return;
      }
      const fromSource: UnifiedAsset[] = [];
      (Array.isArray(result.value) ? result.value : []).forEach((entity: any) => {
        // A gateway is network equipment, not a sensor or a map asset.
        if (isGatewayDevice({ ...entity, type: entity.type || type })) return;
        try {
          fromSource.push(normalizeToAsset({ ...entity, type: entity.type || type }));
        } catch (e) {
          logger.warn(`[useAssets] Failed to normalize ${type}:`, entity.id, e);
        }
      });
      lastGood.current.set(type, fromSource);
      fromSource.forEach((asset) => {
        // A robot machine comes with the robots and with the machines.
        if (type === 'ManufacturingMachine' && allAssets.some((a) => a.id === asset.id)) return;
        allAssets.push(asset);
      });
    });

    if (failed.length > 0) {
      logger.error(`[useAssets] ${failed.length} of ${results.length} asset reads failed:`, failed.join(', '));
    }
    logger.log(`[useAssets] Loaded ${allAssets.length} assets`);
    setAssets(allAssets);
    // A load with a missing read is kept, but read again at the next chance.
    if (ticket) memoryRef.current?.remember(ticket, allAssets, lastGood.current, failed.length > 0);
    setIncomplete(failed.length > 0);
    setIsLoading(false);
    setIsRefreshing(false);
  }, []);
  
  // Auto-fetch on mount: not again when this visit already loaded the list and nothing changed since.
  useEffect(() => {
    if (!autoFetch) return;
    if (!kept) fetchAssets();
    else if (kept.stale) fetchAssets(true);
  }, [autoFetch, fetchAssets, kept]);

  // An element created, changed or deleted elsewhere on the page: show it without a reload.
  // The list now belonging to someone else: nothing of the previous owner stays on screen or as a fallback.
  useEffect(() => memory?.subscribe((reason) => {
    if (reason === 'owner') {
      // A list opened after the change is already reading for the new owner.
      if (loadingFor.current === memory.begin().owner) return;
      lastGood.current = new Map();
      setAssets([]);
      fetchAssets();
    } else {
      fetchAssets(true);
    }
  }), [memory, fetchAssets]);
  
  // Polling
  useEffect(() => {
    if (pollingInterval > 0) {
      const interval = setInterval(() => fetchAssets(true), pollingInterval);
      return () => clearInterval(interval);
    }
  }, [pollingInterval, fetchAssets]);
  
  // ==========================================================================
  // Computed Values
  // ==========================================================================
  
  const filteredAssets = useMemo(() => {
    const filtered = filterAssets(assets, filters);
    return sortAssets(filtered, sort);
  }, [assets, filters, sort]);
  
  const countsByCategory = useMemo(() => {
    const counts: Record<AssetCategory, number> = {
      parcels: 0,
      sensors: 0,
      fleet: 0,
      infrastructure: 0,
      vegetation: 0,
      livestock: 0,
      water: 0,
      weather: 0,
    };
    assets.forEach(asset => {
      counts[asset.category]++;
    });
    return counts;
  }, [assets]);
  
  const countsByType = useMemo(() => {
    const counts: Record<string, number> = {};
    assets.forEach(asset => {
      counts[asset.type] = (counts[asset.type] || 0) + 1;
    });
    return counts;
  }, [assets]);
  
  // ==========================================================================
  // Filter Actions
  // ==========================================================================
  
  const setFilters = useCallback((newFilters: Partial<AssetFilters>) => {
    setFiltersState(prev => ({ ...prev, ...newFilters }));
  }, []);
  
  const resetFilters = useCallback(() => {
    setFiltersState(DEFAULT_FILTERS);
  }, []);
  
  // ==========================================================================
  // Selection Actions
  // ==========================================================================
  
  const selectAsset = useCallback((id: string) => {
    setSelectedAssets(prev => new Set(prev).add(id));
  }, []);
  
  const deselectAsset = useCallback((id: string) => {
    setSelectedAssets(prev => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
  }, []);
  
  const toggleAsset = useCallback((id: string) => {
    setSelectedAssets(prev => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);
  
  const selectAll = useCallback(() => {
    setSelectedAssets(new Set(filteredAssets.map(a => a.id)));
  }, [filteredAssets]);
  
  const deselectAll = useCallback(() => {
    setSelectedAssets(new Set());
  }, []);
  
  const isSelected = useCallback((id: string) => {
    return selectedAssets.has(id);
  }, [selectedAssets]);
  
  // ==========================================================================
  // Bulk Actions
  // ==========================================================================
  
  const deleteAssets = useCallback(async (ids: string[]) => {
    if (ids.length === 0) return;
    
    // Note: Confirmation is now handled by the component (DeleteConfirmationModal)
    // This function only performs the actual deletion
    
    setIsRefreshing(true);
    
    try {
      // Delete each asset
      const deletePromises = ids.map(async (id) => {
        const asset = assets.find(a => a.id === id);
        if (!asset) return;
        
        // Call appropriate delete API based on type
        if (asset.type === 'AgriParcel') {
          await parcelApi.deleteParcel(id);
        } else {
          await api.deleteSDMEntity(asset.type, id);
        }
      });
      
      const outcomes = await Promise.allSettled(deletePromises);
      const failed = outcomes.flatMap((outcome, index) =>
        outcome.status === 'rejected' ? [{ id: ids[index], reason: failureReason(outcome.reason) }] : []);
      const kept = new Set(failed.map(f => f.id));
      for (const [index, outcome] of outcomes.entries()) {
        if (outcome.status === 'rejected') logger.error('[useAssets] Deleting failed:', ids[index], outcome.reason);
      }

      // Refresh; only what was deleted leaves the selection.
      // On the map page the page is told too (its map draws these elements); the list reads again either way.
      if (memoryRef.current) memoryRef.current.changedInList();
      else await fetchAssets(true);
      setSelectedAssets(prev => {
        const next = new Set(prev);
        ids.forEach(id => { if (!kept.has(id)) next.delete(id); });
        return next;
      });

      if (failed.length > 0) throw new AssetDeletionError(ids.length - failed.length, failed);
    } catch (err: any) {
      // A deletion the server refused is the caller's to tell; the list itself loaded fine.
      if (err instanceof AssetDeletionError) throw err;
      logger.error('[useAssets] Error deleting assets:', err);
      setError(failureMessage(t, err, t('entities.assets.delete_error')));
      throw err; // Re-throw so caller can handle it
    } finally {
      setIsRefreshing(false);
    }
  }, [assets, fetchAssets]);
  
  const exportAssets = useCallback((ids: string[], format: 'json' | 'csv') => {
    const assetsToExport = ids.length > 0 
      ? assets.filter(a => ids.includes(a.id))
      : filteredAssets;
    
    if (assetsToExport.length === 0) {
      toast.error(t('entities.assets.export_empty'));
      return;
    }
    
    let content: string;
    let filename: string;
    let mimeType: string;
    
    if (format === 'json') {
      content = JSON.stringify(assetsToExport.map(a => a.rawEntity), null, 2);
      filename = `assets_export_${new Date().toISOString().split('T')[0]}.json`;
      mimeType = 'application/json';
    } else {
      // CSV format
      const headers = ['id', 'type', 'name', 'category', 'status', 'municipality', 'coordinates'];
      const rows = assetsToExport.map(a => [
        a.id,
        a.type,
        `"${a.name.replace(/"/g, '""')}"`,
        a.category,
        a.status,
        a.municipality || '',
        a.coordinates ? `"${a.coordinates.join(', ')}"` : '',
      ]);
      
      content = [headers.join(','), ...rows.map(r => r.join(','))].join('\n');
      filename = `assets_export_${new Date().toISOString().split('T')[0]}.csv`;
      mimeType = 'text/csv';
    }
    
    // Download file
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }, [assets, filteredAssets, t, toast]);
  
  // ==========================================================================
  // Utility Functions
  // ==========================================================================
  
  const getAssetById = useCallback((id: string) => {
    return assets.find(a => a.id === id);
  }, [assets]);
  
  const getAssetsByType = useCallback((type: string) => {
    return assets.filter(a => a.type === type);
  }, [assets]);
  
  const getAssetsByCategory = useCallback((category: AssetCategory) => {
    return assets.filter(a => a.category === category);
  }, [assets]);
  
  // ==========================================================================
  // Return
  // ==========================================================================
  
  return {
    // Data
    assets,
    filteredAssets,
    selectedAssets,
    
    // Loading states
    isLoading,
    isRefreshing,
    error,
    incomplete,
    
    // Counts
    countsByCategory,
    countsByType,
    totalCount: assets.length,
    filteredCount: filteredAssets.length,
    
    // Filters
    filters,
    setFilters,
    resetFilters,
    
    // Sorting
    sort,
    setSort,
    
    // Selection
    selectAsset,
    deselectAsset,
    toggleAsset,
    selectAll,
    deselectAll,
    isSelected,
    
    // Actions
    refresh: () => fetchAssets(true),
    deleteAssets,
    exportAssets,
    
    // Utilities
    getAssetById,
    getAssetsByType,
    getAssetsByCategory,
  };
}

export default useAssets;

