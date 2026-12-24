// =============================================================================
// Asset Category Navigation - Category Pills for Quick Filtering
// =============================================================================

import React, { memo } from 'react';
import {
  Map,
  Gauge,
  Truck,
  Building,
  Trees,
  Beef,
  Droplets,
  CloudSun,
  LayoutGrid,
} from 'lucide-react';
import { AssetCategory, categoryLabel } from '@/types/assets';
import { useI18n } from '@/context/I18nContext';
import { Button } from '@nekazari/ui-kit';

// =============================================================================
// Icon Map
// =============================================================================

const CATEGORY_ICONS: Record<AssetCategory | 'all', React.ComponentType<{ className?: string }>> = {
  all: LayoutGrid,
  parcels: Map,
  sensors: Gauge,
  fleet: Truck,
  infrastructure: Building,
  vegetation: Trees,
  livestock: Beef,
  water: Droplets,
  weather: CloudSun,
};

// =============================================================================
// Props
// =============================================================================

export interface AssetCategoryNavProps {
  activeCategory: AssetCategory | null;
  countsByCategory: Record<AssetCategory, number>;
  onCategoryChange: (category: AssetCategory | null) => void;
  compact?: boolean;
}

// =============================================================================
// Component
// =============================================================================

export const AssetCategoryNav: React.FC<AssetCategoryNavProps> = memo(({
  activeCategory,
  countsByCategory,
  onCategoryChange,
  compact = false,
}) => {
  const { t } = useI18n();
  const totalCount = Object.values(countsByCategory).reduce((a, b) => a + b, 0);
  
  const categories: (AssetCategory | 'all')[] = [
    'all',
    'parcels',
    'sensors',
    'fleet',
    'vegetation',
    'infrastructure',
    'water',
    'weather',
    'livestock',
  ];
  
  // Filter out categories with 0 items (except 'all')
  const visibleCategories = categories.filter(cat => 
    cat === 'all' || (countsByCategory[cat as AssetCategory] || 0) > 0
  );
  
  return (
    <div className="flex-shrink-0 px-4 py-2 border-b border-nkz-border bg-transparent">
      <div className="flex items-center gap-1 overflow-x-auto scrollbar-hide">
        {visibleCategories.map(cat => {
          const isAll = cat === 'all';
          const isActive = isAll ? activeCategory === null : activeCategory === cat;
          const count = isAll ? totalCount : (countsByCategory[cat as AssetCategory] || 0);
          const Icon = CATEGORY_ICONS[cat];
          
          // Color classes based on category
          const colorClasses: Record<string, { active: string; inactive: string }> = {
            all: {
              active: 'bg-nkz-surface-inverse text-nkz-text-on-inverse hover:bg-nkz-surface-inverse',
              inactive: 'bg-nkz-surface-sunken text-nkz-text-secondary hover:bg-nkz-border'
            },
            parcels: {
              active: 'bg-green-600 text-white',
              inactive: 'bg-nkz-success-soft text-nkz-success-strong hover:bg-nkz-success-soft'
            },
            sensors: {
              active: 'bg-teal-600 text-white',
              inactive: 'bg-teal-50 text-teal-700 hover:bg-teal-100'
            },
            fleet: {
              active: 'bg-indigo-600 text-white',
              inactive: 'bg-indigo-50 text-indigo-700 hover:bg-indigo-100'
            },
            infrastructure: {
              active: 'bg-slate-600 text-white',
              inactive: 'bg-nkz-surface-sunken text-nkz-text-secondary hover:bg-nkz-border'
            },
            vegetation: {
              active: 'bg-emerald-600 text-white',
              inactive: 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
            },
            livestock: {
              active: 'bg-amber-600 text-white',
              inactive: 'bg-amber-50 text-amber-700 hover:bg-amber-100'
            },
            water: {
              active: 'bg-blue-600 text-white',
              inactive: 'bg-nkz-info-soft text-nkz-info-strong hover:bg-nkz-info-soft'
            },
            weather: {
              active: 'bg-sky-600 text-white',
              inactive: 'bg-sky-50 text-sky-700 hover:bg-sky-100'
            },
          };
          
          const colors = colorClasses[cat] || colorClasses.all;
          
          return (
            <Button
              key={cat}
              onClick={() => onCategoryChange(isAll ? null : cat as AssetCategory)}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-all ${
                isActive ? colors.active : colors.inactive
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {!compact && (
                <span>
                  {isAll ? t('entities.categories.all') : categoryLabel(cat as AssetCategory, t)}
                </span>
              )}
              <span className={`px-1.5 py-0.5 rounded-full text-[10px] ${
                isActive 
                  ? 'bg-white/20' 
                  : 'bg-nkz-border'
              }`}>
                {count}
              </span>
            </Button>
          );
        })}
      </div>
    </div>
  );
});

AssetCategoryNav.displayName = 'AssetCategoryNav';

export default AssetCategoryNav;

