// =============================================================================
// Asset Filters Panel - Advanced Filtering UI
// =============================================================================

import React, { memo, useMemo } from 'react';
import { X, RotateCcw, Check } from 'lucide-react';
import {
  AssetFilters,
  AssetStatus,
  ASSET_TYPE_REGISTRY,
  assetTypeLabel,
} from '@/types/assets';
import { useI18n } from '@/context/I18nContext';
import { Button } from '@nekazari/ui-kit';

// =============================================================================
// Props
// =============================================================================

export interface AssetFiltersPanelProps {
  filters: AssetFilters;
  countsByType: Record<string, number>;
  onFiltersChange: (filters: Partial<AssetFilters>) => void;
  onReset: () => void;
  onClose: () => void;
}

// =============================================================================
// Component
// =============================================================================

export const AssetFiltersPanel: React.FC<AssetFiltersPanelProps> = memo(({
  filters,
  countsByType,
  onFiltersChange,
  onReset,
  onClose,
}) => {
  const { t } = useI18n();

  // Group types by category
  const typesByCategory = useMemo(() => {
    const groups: Record<string, { type: string; label: string; count: number }[]> = {};
    
    Object.entries(ASSET_TYPE_REGISTRY).forEach(([type, info]) => {
      const category = info.category;
      if (!groups[category]) {
        groups[category] = [];
      }
      groups[category].push({
        type,
        label: assetTypeLabel(type, t),
        count: countsByType[type] || 0,
      });
    });
    
    // Sort each group by count
    Object.values(groups).forEach(group => {
      group.sort((a, b) => b.count - a.count);
    });
    
    return groups;
  }, [countsByType, t]);
  
  // Count active filters
  const activeFilterCount = useMemo(() => {
    let count = 0;
    if (filters.types.length > 0) count += filters.types.length;
    if (filters.statuses.length > 0) count += filters.statuses.length;
    if (filters.hasLocation !== null) count++;
    if (filters.municipality) count++;
    return count;
  }, [filters]);
  
  // Toggle type filter
  const toggleType = (type: string) => {
    const current = filters.types;
    const newTypes = current.includes(type)
      ? current.filter(t => t !== type)
      : [...current, type];
    onFiltersChange({ types: newTypes });
  };
  
  // Toggle status filter
  const toggleStatus = (status: AssetStatus) => {
    const current = filters.statuses;
    const newStatuses = current.includes(status)
      ? current.filter(s => s !== status)
      : [...current, status];
    onFiltersChange({ statuses: newStatuses });
  };
  
  // Status options
  const statusOptions: { value: AssetStatus; label: string; color: string }[] = [
    { value: 'active', label: t('entities.status.active'), color: 'bg-nkz-success' },
    { value: 'inactive', label: t('entities.status.inactive'), color: 'bg-slate-400' },
    { value: 'maintenance', label: t('entities.status.maintenance'), color: 'bg-amber-500' },
    { value: 'error', label: t('entities.status.error'), color: 'bg-nkz-danger' },
    { value: 'offline', label: t('entities.status.offline'), color: 'bg-slate-300' },
  ];
  
  return (
    <div className="flex-shrink-0 border-b border-nkz-border bg-nkz-surface">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-nkz-border">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium text-nkz-text-secondary">{t('entities.filters.title')}</span>
          {activeFilterCount > 0 && (
            <span className="text-xs px-1.5 py-0.5 rounded-full bg-nkz-info-soft text-nkz-info-strong">
              {activeFilterCount}
            </span>
          )}
        </div>
        
        <div className="flex items-center gap-1">
          {activeFilterCount > 0 && (
            <Button variant="ghost"
              onClick={onReset}
              className="flex items-center gap-1 px-2 py-1 text-xs text-nkz-text-secondary hover:text-nkz-text-primary hover:bg-nkz-surface-sunken rounded"
            >
              <RotateCcw className="w-3 h-3" />
              {t('entities.filters.clear')}
            </Button>
          )}
          <Button variant="ghost"
            onClick={onClose}
            className="p-1 rounded hover:bg-nkz-surface-sunken text-nkz-text-muted hover:text-nkz-text-primary"
          >
            <X className="w-4 h-4" />
          </Button>
        </div>
      </div>
      
      {/* Filter Content */}
      <div className="p-4 space-y-4 max-h-80 overflow-y-auto">
        {/* Status Filter */}
        <div>
          <h4 className="text-xs font-medium text-nkz-text-muted uppercase tracking-wider mb-2">
            {t('entities.filters.status')}
          </h4>
          <div className="flex flex-wrap gap-2">
            {statusOptions.map(({ value, label, color }) => {
              const isActive = filters.statuses.includes(value);
              return (
                <Button variant="ghost"
                  key={value}
                  onClick={() => toggleStatus(value)}
                  className={`flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-all ${
                    isActive
                      ? 'bg-blue-600 text-white'
                      : 'bg-nkz-surface-sunken text-nkz-text-secondary hover:bg-nkz-border'
                  }`}
                >
                  <span className={`w-2 h-2 rounded-full ${color}`} />
                  {label}
                  {isActive && <Check className="w-3 h-3" />}
                </Button>
              );
            })}
          </div>
        </div>
        
        {/* Location Filter */}
        <div>
          <h4 className="text-xs font-medium text-nkz-text-muted uppercase tracking-wider mb-2">
            {t('entities.filters.location')}
          </h4>
          <div className="flex gap-2">
            <Button variant="ghost"
              onClick={() => onFiltersChange({ 
                hasLocation: filters.hasLocation === true ? null : true 
              })}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-all ${
                filters.hasLocation === true
                  ? 'bg-blue-600 text-white'
                  : 'bg-nkz-surface-sunken text-nkz-text-secondary hover:bg-nkz-border'
              }`}
            >
              {t('entities.filters.with_location')}
              {filters.hasLocation === true && <Check className="w-3 h-3" />}
            </Button>
            <Button variant="ghost"
              onClick={() => onFiltersChange({ 
                hasLocation: filters.hasLocation === false ? null : false 
              })}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-all ${
                filters.hasLocation === false
                  ? 'bg-blue-600 text-white'
                  : 'bg-nkz-surface-sunken text-nkz-text-secondary hover:bg-nkz-border'
              }`}
            >
              {t('entities.filters.without_location')}
              {filters.hasLocation === false && <Check className="w-3 h-3" />}
            </Button>
          </div>
        </div>
        
        {/* Type Filter by Category */}
        <div>
          <h4 className="text-xs font-medium text-nkz-text-muted uppercase tracking-wider mb-2">
            {t('entities.filters.asset_types')}
          </h4>
          
          <div className="space-y-3">
            {Object.entries(typesByCategory).map(([category, types]) => {
              // Only show categories with items
              const hasItems = types.some(t => t.count > 0);
              if (!hasItems) return null;
              
              return (
                <div key={category}>
                  <p className="text-xs text-nkz-text-muted mb-1.5 capitalize">{category}</p>
                  <div className="flex flex-wrap gap-1.5">
                    {types
                      .filter(t => t.count > 0)
                      .map(({ type, label, count }) => {
                        const isActive = filters.types.includes(type);
                        return (
                          <Button variant="ghost"
                            key={type}
                            onClick={() => toggleType(type)}
                            className={`flex items-center gap-1 px-2 py-1 rounded text-xs transition-all ${
                              isActive
                                ? 'bg-blue-600 text-white'
                                : 'bg-nkz-surface-sunken text-nkz-text-secondary hover:bg-nkz-border'
                            }`}
                          >
                            {label}
                            <span className={`text-[10px] ${
                              isActive ? 'text-blue-200' : 'text-nkz-text-muted'
                            }`}>
                              {count}
                            </span>
                          </Button>
                        );
                      })}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
});

AssetFiltersPanel.displayName = 'AssetFiltersPanel';

export default AssetFiltersPanel;

