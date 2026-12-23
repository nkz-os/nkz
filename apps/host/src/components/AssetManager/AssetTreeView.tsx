// =============================================================================
// Asset Tree View - Hierarchical View with FIWARE Relationships
// =============================================================================
// Displays assets nested under their parent parcel. The parent comes from the
// entity's relationships (see resolveParentRelationship); children are listed
// directly under the parcel, ordered by type.

import React, { memo, useState, useMemo, useCallback } from 'react';
import {
/* eslint-disable @typescript-eslint/no-explicit-any */
  ChevronRight,
  ChevronDown,
  MapPin,
  Gauge,
  TreeDeciduous,
  Building2,
  Droplets,
  Box,
  Grid2x2,
  Layers,
  Warehouse,
  MoreVertical,
  FolderTree,
  CloudSun,
  Truck,
  Beef,
} from 'lucide-react';
import { UnifiedAsset, assetTypeLabel } from '@/types/assets';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { buildAssetTree, type AssetTreeNode } from './assetTree';

// =============================================================================
// Types
// =============================================================================

export interface AssetTreeViewProps {
  assets: UnifiedAsset[];
  selectedAssets: Set<string>;
  onToggleSelect: (id: string) => void;
  onAssetClick: (asset: UnifiedAsset) => void;
  onContextMenu: (e: React.MouseEvent, asset: UnifiedAsset) => void;
  onAssignParent?: (asset: UnifiedAsset) => void;
}

// =============================================================================
// Helper Functions
// =============================================================================

/**
 * Get icon for asset type
 */
function getAssetIcon(asset: UnifiedAsset): React.ReactNode {
  const iconClass = "w-4 h-4";

  switch (asset.type) {
    case 'AgriParcelZone':
      return <Grid2x2 className={`${iconClass} text-nkz-success-strong`} />;
    case 'AgriSoil':
    case 'AgriSoilExtended':
      return <Layers className={`${iconClass} text-amber-700`} />;
    case 'AgriFarm':
    case 'AgriGreenhouse':
      return <Warehouse className={`${iconClass} text-nkz-text-secondary`} />;
  }

  switch (asset.category) {
    case 'parcels':
      return <MapPin className={`${iconClass} text-nkz-success`} />;
    case 'vegetation':
      return <TreeDeciduous className={`${iconClass} text-emerald-600`} />;
    case 'sensors':
      return <Gauge className={`${iconClass} text-teal-600`} />;
    case 'infrastructure':
      return <Building2 className={`${iconClass} text-nkz-text-secondary`} />;
    case 'water':
      return <Droplets className={`${iconClass} text-nkz-info`} />;
    case 'weather':
      return <CloudSun className={`${iconClass} text-sky-600`} />;
    case 'fleet':
      return <Truck className={`${iconClass} text-nkz-text-secondary`} />;
    case 'livestock':
      return <Beef className={`${iconClass} text-amber-700`} />;
    default:
      return <Box className={`${iconClass} text-nkz-text-muted`} />;
  }
}

// =============================================================================
// Tree Node Component
// =============================================================================

interface TreeNodeRowProps {
  node: AssetTreeNode;
  depth: number;
  expandedNodes: Set<string>;
  selectedAssets: Set<string>;
  onToggleExpand: (id: string) => void;
  onToggleSelect: (id: string) => void;
  onAssetClick: (asset: UnifiedAsset) => void;
  onContextMenu: (e: React.MouseEvent, asset: UnifiedAsset) => void;
  onAssignParent?: (asset: UnifiedAsset) => void;
}

const TreeNodeRow: React.FC<TreeNodeRowProps> = memo(({
  node,
  depth,
  expandedNodes,
  selectedAssets,
  onToggleExpand,
  onToggleSelect,
  onAssetClick,
  onContextMenu,
  onAssignParent,
}) => {
  const { asset, children, childCount } = node;
  const isExpanded = expandedNodes.has(asset.id);
  const isSelected = selectedAssets.has(asset.id);
  const hasChildren = children.length > 0;
  const { t } = useI18n();
  
  // Indent based on depth
  const paddingLeft = 12 + (depth * 20);
  
  return (
    <>
      {/* Node Row */}
      <div
        className={`flex items-center gap-2 py-2 px-2 cursor-pointer transition-colors group ${
          isSelected
            ? 'bg-nkz-border hover:bg-nkz-border'
            : 'hover:bg-nkz-surface-sunken'
        }`}
        style={{ paddingLeft }}
        onClick={() => onAssetClick(asset)}
        onContextMenu={(e) => onContextMenu(e, asset)}
      >
        {/* Expand/Collapse Button */}
        <Button variant="ghost"
          onClick={((e: any) => {
            e.stopPropagation();
            if (hasChildren) onToggleExpand(asset.id);
          }) as any}
          className={`flex-shrink-0 w-5 h-5 flex items-center justify-center rounded transition-colors ${
            hasChildren 
              ? 'hover:bg-nkz-border text-nkz-text-muted' 
              : 'text-transparent'
          }`}
        >
          {hasChildren && (
            isExpanded 
              ? <ChevronDown className="w-4 h-4" />
              : <ChevronRight className="w-4 h-4" />
          )}
        </Button>
        
        {/* Icon */}
        <div className="flex-shrink-0">
          {getAssetIcon(asset)}
        </div>
        
        {/* Name & Info */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="font-medium text-sm text-nkz-text-primary truncate">
              {asset.name}
            </span>
            {hasChildren && (
              <span className="text-xs px-1.5 py-0.5 rounded-full bg-nkz-surface-sunken text-nkz-text-muted">
                {childCount}
              </span>
            )}
            {asset.extraParentCount ? (
              <span className="text-xs px-1.5 py-0.5 rounded-full bg-nkz-surface-sunken text-nkz-text-muted flex-shrink-0">
                {t('entities.assets.extra_parcels', { count: asset.extraParentCount })}
              </span>
            ) : null}
          </div>
          <p className="text-xs text-nkz-text-muted truncate">
            {assetTypeLabel(asset.type, t)}
            {asset.municipality && ` • ${asset.municipality}`}
          </p>
        </div>
        
        {/* Status Indicator */}
        <div className="flex-shrink-0">
          <span className={`w-2 h-2 rounded-full inline-block ${
            asset.status === 'active' ? 'bg-nkz-success' :
            asset.status === 'error' ? 'bg-nkz-danger' :
            asset.status === 'maintenance' ? 'bg-amber-500' :
            'bg-slate-300'
          }`} />
        </div>
        
        {/* Actions (visible on hover) */}
        <div className="flex-shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">
          <Button variant="ghost"
            onClick={((e: any) => {
              e.stopPropagation();
              onContextMenu(e, asset);
            }) as any}
            className="p-1 rounded hover:bg-nkz-border text-nkz-text-muted"
          >
            <MoreVertical className="w-4 h-4" />
          </Button>
        </div>
      </div>
      
      {/* Children (if expanded) */}
      {isExpanded && children.map(childNode => (
        <TreeNodeRow
          key={childNode.asset.id}
          node={childNode}
          depth={depth + 1}
          expandedNodes={expandedNodes}
          selectedAssets={selectedAssets}
          onToggleExpand={onToggleExpand}
          onToggleSelect={onToggleSelect}
          onAssetClick={onAssetClick}
          onContextMenu={onContextMenu}
          onAssignParent={onAssignParent}
        />
      ))}
    </>
  );
});

TreeNodeRow.displayName = 'TreeNodeRow';

/** Ids of the parcels, at any depth, that have something nested under them. */
function parcelsWithChildren(nodes: AssetTreeNode[], ids: Set<string> = new Set()): Set<string> {
  for (const node of nodes) {
    if (node.asset.type === 'AgriParcel' && node.children.length > 0) ids.add(node.asset.id);
    parcelsWithChildren(node.children, ids);
  }
  return ids;
}

// =============================================================================
// Main Component
// =============================================================================

export const AssetTreeView: React.FC<AssetTreeViewProps> = ({
  assets,
  selectedAssets,
  onToggleSelect,
  onAssetClick,
  onContextMenu,
  onAssignParent,
}) => {
  const { t } = useI18n();

  // Build tree structure
  const tree = useMemo(() => buildAssetTree(assets), [assets]);

  // Parcels start open so what hangs from them shows at once
  const [expandedNodes, setExpandedNodes] = useState<Set<string>>(() => parcelsWithChildren(tree));
  
  // Count orphans (assets without parent that aren't parcels)
  const orphanCount = useMemo(() => {
    return tree.filter(node => 
      node.asset.category !== 'parcels' && 
      !node.asset.parentId
    ).length;
  }, [tree]);
  
  // Toggle expand
  const handleToggleExpand = useCallback((id: string) => {
    setExpandedNodes(prev => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);
  
  // Expand all
  const handleExpandAll = useCallback(() => {
    const allIds = new Set<string>();
    const collectIds = (nodes: AssetTreeNode[]) => {
      nodes.forEach(node => {
        if (node.children.length > 0) {
          allIds.add(node.asset.id);
          collectIds(node.children);
        }
      });
    };
    collectIds(tree);
    setExpandedNodes(allIds);
  }, [tree]);
  
  // Collapse all
  const handleCollapseAll = useCallback(() => {
    setExpandedNodes(new Set());
  }, []);
  
  return (
    <div className="h-full flex flex-col">
      {/* Tree Header */}
      <div className="flex-shrink-0 px-4 py-2 border-b border-nkz-border flex items-center justify-between">
        <div className="flex items-center gap-2 text-xs text-nkz-text-muted">
          <FolderTree className="w-4 h-4" />
          <span>{t('entities.assets.view_tree')}</span>
          {orphanCount > 0 && (
            <span className="px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 text-[10px]">
              {t('entities.assets.tree.unassigned', { count: orphanCount })}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost"
            onClick={handleExpandAll}
            className="text-xs text-nkz-text-muted hover:text-nkz-text-primary px-2 py-1 rounded hover:bg-nkz-surface-sunken"
          >
            {t('entities.assets.tree.expand_all')}
          </Button>
          <Button variant="ghost"
            onClick={handleCollapseAll}
            className="text-xs text-nkz-text-muted hover:text-nkz-text-primary px-2 py-1 rounded hover:bg-nkz-surface-sunken"
          >
            {t('entities.assets.tree.collapse_all')}
          </Button>
        </div>
      </div>
      
      {/* Tree Content */}
      <div className="flex-1 overflow-y-auto">
        {tree.length === 0 ? (
          <div className="flex items-center justify-center h-full text-sm text-nkz-text-muted">
            {t('entities.assets.tree.empty')}
          </div>
        ) : (
          <div className="py-1">
            {tree.map(node => (
              <TreeNodeRow
                key={node.asset.id}
                node={node}
                depth={0}
                expandedNodes={expandedNodes}
                selectedAssets={selectedAssets}
                onToggleExpand={handleToggleExpand}
                onToggleSelect={onToggleSelect}
                onAssetClick={onAssetClick}
                onContextMenu={onContextMenu}
                onAssignParent={onAssignParent}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
};

export default AssetTreeView;

