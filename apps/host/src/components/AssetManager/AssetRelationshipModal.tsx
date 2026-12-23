// =============================================================================
// Asset Relationship Modal - Assign Parent Entity (FIWARE Relationships)
// =============================================================================
// Modal that places an entity under a parcel. The broker operations come from
// planParentChange (merge-patch hasAgriParcel to assign, DELETE to remove).

import React, { useState, useMemo, useCallback } from 'react';
import {
/* eslint-disable @typescript-eslint/no-explicit-any */
  X,
  Search,
  MapPin,
  Link2,
  Unlink,
  Loader2,
  AlertCircle,
  CheckCircle,
} from 'lucide-react';
import api, { invalidateEntityCache } from '@/services/api';
import { UnifiedAsset, assetTypeLabel } from '@/types/assets';
import { logger } from '@/utils/logger';
import { Button, Checkbox, Input } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { useAuth } from '@/context/KeycloakAuthContext';
import { DATALOGGER_INSTALLER_ROLES } from '@/services/dataloggersApi';
import { DeviceDeployments, readDeviceProfileCode } from './DeviceDeployments';
import {
  deviceLinks,
  parkOptionsFor,
  readControlledLinks,
  readForeignLinks,
  readLinkOwner,
  readParcelLinks,
  toParkOption,
} from '@/utils/parcelLinks';
import { SensorOwnerSelect } from '../EntityWizard/SensorOwnerSelect';
import {
  canRemoveParent,
  isParcelLinkedDevice,
  planParcelLinksChange,
  planParentChange,
  type ParentChangeOperation,
} from './parentAssignment';

// =============================================================================
// Types
// =============================================================================

export interface AssetRelationshipModalProps {
  /** The asset to assign a parent to */
  asset: UnifiedAsset;
  /** Parcels the asset can be placed under */
  potentialParents: UnifiedAsset[];
  /** Solar parks a sensor can belong to (only used for Devices) */
  solarParks?: UnifiedAsset[];
  /** Close modal callback */
  onClose: () => void;
  /** Success callback - called after relationship is updated */
  onSuccess: () => void;
}

// =============================================================================
// Helper Functions
// =============================================================================

async function applyOperation(entityId: string, operation: ParentChangeOperation): Promise<void> {
  if (operation.kind === 'merge') {
    await api.mergeSDMEntity(entityId, operation.fragment);
    return;
  }
  try {
    await api.deleteSDMEntityAttribute(entityId, operation.attribute);
  } catch (err: unknown) {
    // Already absent: the removal is idempotent.
    if ((err as { response?: { status?: number } })?.response?.status !== 404) throw err;
  }
}

// =============================================================================
// Component
// =============================================================================

export const AssetRelationshipModal: React.FC<AssetRelationshipModalProps> = ({
  asset,
  potentialParents,
  solarParks = [],
  onClose,
  onSuccess,
}) => {
  const { t } = useI18n();
  const canInstall = useAuth().hasAnyRole(DATALOGGER_INSTALLER_ROLES);
  const [showDeployments, setShowDeployments] = useState(false);

  // State
  const [search, setSearch] = useState('');
  const [selectedParentId, setSelectedParentId] = useState<string | null>(asset.parentId || null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const isDevice = isParcelLinkedDevice(asset);
  const initialLinks = useMemo(() => readParcelLinks(asset.rawEntity), [asset.rawEntity]);
  const initialControlled = useMemo(() => readControlledLinks(asset.rawEntity), [asset.rawEntity]);
  const foreignLinks = useMemo(() => readForeignLinks(asset.rawEntity), [asset.rawEntity]);
  const initialOwner = useMemo(() => {
    const owner = readLinkOwner(asset.rawEntity);
    return owner?.kind === 'park' ? owner.urn : null;
  }, [asset.rawEntity]);
  const [selectedLinks, setSelectedLinks] = useState<string[]>(initialLinks);
  const [ownerParkId, setOwnerParkId] = useState<string | null>(initialOwner);

  const parkOptions = useMemo(() => {
    const options = parkOptionsFor(
      solarParks.map(p => toParkOption(p.rawEntity as Record<string, unknown>)),
      selectedLinks,
    );
    // An owner park that was not loaded stays listed, so it is never dropped unseen.
    if (ownerParkId && !options.some(o => o.id === ownerParkId) && !solarParks.some(p => p.id === ownerParkId)) {
      options.push({ id: ownerParkId, name: ownerParkId, parcelUrns: [] });
    }
    return options;
  }, [solarParks, selectedLinks, ownerParkId]);
  // A foreign URN stored first is the owner; it stays first unless the user picks a park.
  const foreignOwner = useMemo(
    () => (initialControlled.length > 0 && foreignLinks.includes(initialControlled[0]) ? initialControlled[0] : null),
    [initialControlled, foreignLinks],
  );
  const nextLinks = useMemo(
    () => (selectedLinks.length > 0 ? deviceLinks(ownerParkId, selectedLinks, foreignLinks, foreignOwner) : []),
    [ownerParkId, selectedLinks, foreignLinks, foreignOwner],
  );
  const linksChanged =
    nextLinks.length !== initialControlled.length || nextLinks.some((urn, i) => urn !== initialControlled[i]);

  const toggleLink = useCallback((id: string, checked: boolean) => {
    const next = checked
      ? (selectedLinks.includes(id) ? selectedLinks : [...selectedLinks, id])
      : (selectedLinks.length > 1 ? selectedLinks.filter(urn => urn !== id) : selectedLinks);
    setSelectedLinks(next);
    // A park owner needs one of its parcels to stay checked.
    const park = ownerParkId ? solarParks.find(p => p.id === ownerParkId) : undefined;
    if (park && parkOptionsFor([toParkOption(park.rawEntity as Record<string, unknown>)], next).length === 0) {
      setOwnerParkId(null);
    }
  }, [selectedLinks, ownerParkId, solarParks]);
  
  // Filter parents by search
  const filteredParents = useMemo(() => {
    if (!search) return potentialParents;
    const searchLower = search.toLowerCase();
    return potentialParents.filter(p =>
      p.name.toLowerCase().includes(searchLower) ||
      p.type.toLowerCase().includes(searchLower) ||
      p.municipality?.toLowerCase().includes(searchLower)
    );
  }, [potentialParents, search]);
  
  // Handle save
  const handleSave = useCallback(async () => {
    if (isDevice ? !linksChanged : selectedParentId === (asset.parentId || null)) {
      // No change
      onClose();
      return;
    }
    
    setIsLoading(true);
    setError(null);
    
    try {
      const operations = isDevice
        ? planParcelLinksChange(asset.rawEntity, nextLinks)
        : planParentChange(asset.rawEntity, selectedParentId);
      for (const operation of operations) {
        await applyOperation(asset.id, operation);
      }
      
      // Drop the cached list so the refresh after onSuccess reads fresh data
      invalidateEntityCache(asset.type);

      setSuccess(true);
      
      // Close after short delay to show success
      setTimeout(() => {
        onSuccess();
        onClose();
      }, 800);
      
    } catch (err: unknown) {
      logger.error('[AssetRelationshipModal] Error updating relationship:', err);
      setError(t('entities.assets.assign.error'));
    } finally {
      setIsLoading(false);
    }
  }, [asset, isDevice, linksChanged, nextLinks, selectedParentId, onClose, onSuccess, t]);
  
  // Handle remove relationship
  const handleRemove = useCallback(() => {
    setSelectedParentId(null);
  }, []);
  
  // Current parent info
  const currentParent = useMemo(() => {
    if (!asset.parentId) return null;
    return potentialParents.find(p => p.id === asset.parentId);
  }, [asset.parentId, potentialParents]);
  
  const selectedParent = useMemo(() => {
    if (!selectedParentId) return null;
    return potentialParents.find(p => p.id === selectedParentId);
  }, [selectedParentId, potentialParents]);
  
  const hasChanges = isDevice ? linksChanged : selectedParentId !== (asset.parentId || null);
  const removable = canRemoveParent(asset.rawEntity);
  
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="bg-nkz-surface rounded-2xl shadow-2xl w-full max-w-lg mx-4 overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 border-b border-nkz-border flex items-center justify-between bg-nkz-surface-sunken">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-nkz-info-soft flex items-center justify-center">
              <Link2 className="w-5 h-5 text-nkz-info" />
            </div>
            <div>
              <h2 className="font-semibold text-nkz-text-primary">{t('entities.assets.assign.title')}</h2>
              <p className="text-sm text-nkz-text-muted">{asset.name}</p>
            </div>
          </div>
          <Button variant="ghost"
            onClick={onClose}
            className="p-2 rounded-lg hover:bg-nkz-surface-sunken text-nkz-text-muted hover:text-nkz-text-primary"
          >
            <X className="w-5 h-5" />
          </Button>
        </div>
        
        {/* Current Assignment */}
        {!isDevice && currentParent && (
          <div className="px-6 py-3 bg-nkz-surface-sunken border-b border-nkz-border">
            <p className="text-xs text-nkz-text-muted mb-1">{t('entities.assets.assign.current')}</p>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <MapPin className="w-4 h-4 text-nkz-success" />
                <span className="font-medium text-sm text-nkz-text-secondary">{currentParent.name}</span>
                <span className="text-xs text-nkz-text-muted">
                  ({assetTypeLabel(currentParent.type, t)})
                </span>
              </div>
              {removable && (
                <Button variant="ghost"
                  onClick={handleRemove}
                  className="flex items-center gap-1 text-xs text-nkz-danger-strong hover:text-nkz-danger-strong px-2 py-1 rounded hover:bg-nkz-danger-soft"
                >
                  <Unlink className="w-3 h-3" />
                  {t('entities.assets.assign.remove')}
                </Button>
              )}
            </div>
          </div>
        )}
        
        {isDevice && (
          <div className="px-6 py-3 border-b border-nkz-border">
            <SensorOwnerSelect
              parks={parkOptions}
              ownerParkId={ownerParkId}
              onChange={setOwnerParkId}
              label={t('wizard.iot.owner_label')}
              parcelLabel={t('wizard.iot.owner_parcel')}
              parkLabel={t('wizard.iot.owner_park')}
            />
          </div>
        )}

        {isDevice && canInstall && (
          <div className="px-6 py-3 border-b border-nkz-border">
            <Button
              variant="ghost"
              data-testid="toggle-deployments"
              onClick={() => setShowDeployments(v => !v)}
            >
              {t('entities.assets.deployments.title')}
            </Button>
            {showDeployments && (
              <div className="mt-2 max-h-96 overflow-y-auto">
                <DeviceDeployments
                  deviceUrn={asset.id}
                  parcelIds={selectedLinks}
                  profileCode={readDeviceProfileCode(asset.rawEntity)}
                />
              </div>
            )}
          </div>
        )}

        {/* Search */}
        <div className="px-6 py-3 border-b border-nkz-border">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-nkz-text-muted" />
            <Input
              type="text"
              placeholder={t('entities.assets.assign.search_placeholder')}
              value={search}
              onChange={(e: any) => setSearch(e.target.value)}
              className="w-full pl-9 pr-4 py-2 text-sm border border-nkz-border rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
            />
          </div>
        </div>
        
        {/* Parent List */}
        <div className="max-h-72 overflow-y-auto">
          {filteredParents.length === 0 ? (
            <div className="px-6 py-8 text-center text-sm text-nkz-text-muted">
              {t('entities.assets.assign.empty')}
            </div>
          ) : (
            filteredParents.map(parent => {
              if (isDevice) {
                const checked = selectedLinks.includes(parent.id);
                return (
                  <div
                    key={parent.id}
                    className="w-full px-6 py-3 flex items-center gap-3 text-left hover:bg-nkz-surface-sunken"
                  >
                    <Checkbox
                      checked={checked}
                      disabled={checked && selectedLinks.length === 1}
                      onChange={(value: boolean) => toggleLink(parent.id, value)}
                    />
                    <div className="flex-1 min-w-0">
                      <p className="font-medium text-sm text-nkz-text-secondary">{parent.name}</p>
                      <p className="text-xs text-nkz-text-muted truncate">
                        {assetTypeLabel(parent.type, t)}
                        {parent.municipality && ` • ${parent.municipality}`}
                      </p>
                    </div>
                  </div>
                );
              }
              const isSelected = selectedParentId === parent.id;
              
              return (
                <Button variant="ghost"
                  key={parent.id}
                  onClick={() => setSelectedParentId(parent.id)}
                  className={`w-full px-6 py-3 flex items-center gap-3 text-left transition-colors ${
                    isSelected
                      ? 'bg-nkz-surface-sunken border-l-2 border-blue-500'
                      : 'hover:bg-nkz-surface-sunken border-l-2 border-transparent'
                  }`}
                >
                  <div className="w-8 h-8 rounded-lg flex items-center justify-center bg-nkz-success-soft">
                    <MapPin className="w-4 h-4 text-nkz-success" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className={`font-medium text-sm ${isSelected ? 'text-nkz-info' : 'text-nkz-text-secondary'}`}>
                      {parent.name}
                    </p>
                    <p className="text-xs text-nkz-text-muted truncate">
                      {assetTypeLabel(parent.type, t)}
                      {parent.municipality && ` • ${parent.municipality}`}
                    </p>
                  </div>
                  {isSelected && (
                    <CheckCircle className="w-5 h-5 text-nkz-info flex-shrink-0" />
                  )}
                </Button>
              );
            })
          )}
        </div>
        
        {/* Footer */}
        <div className="px-6 py-4 border-t border-nkz-border bg-nkz-surface-sunken flex items-center justify-between">
          {/* Status */}
          <div className="text-sm">
            {error && (
              <div className="flex items-center gap-2 text-nkz-danger-strong">
                <AlertCircle className="w-4 h-4" />
                {error}
              </div>
            )}
            {success && (
              <div className="flex items-center gap-2 text-nkz-success-strong">
                <CheckCircle className="w-4 h-4" />
                {t('entities.assets.assign.updated')}
              </div>
            )}
            {!error && !success && isDevice && selectedLinks.length === 1 && (
              <span className="text-nkz-text-muted">{t('entities.assets.assign.last_parcel')}</span>
            )}
            {!error && !success && !isDevice && selectedParent && (
              <span className="text-nkz-text-muted">
                {t('entities.assets.assign.located_in')}: <span className="font-medium text-nkz-text-secondary">{selectedParent.name}</span>
              </span>
            )}
            {!error && !success && !isDevice && !selectedParent && asset.parentId && (
              <span className="text-amber-600">
                {t('entities.assets.assign.will_remove')}
              </span>
            )}
          </div>
          
          {/* Actions */}
          <div className="flex items-center gap-2">
            <Button variant="ghost"
              onClick={onClose}
              disabled={isLoading}
              className="px-4 py-2 text-sm font-medium text-nkz-text-secondary hover:text-nkz-text-primary hover:bg-nkz-surface-sunken rounded-lg transition-colors"
            >
              {t('entities.assets.assign.cancel')}
            </Button>
            <Button variant="ghost"
              onClick={handleSave}
              disabled={isLoading || !hasChanges || success}
              className={`px-4 py-2 text-sm font-medium rounded-lg transition-colors flex items-center gap-2 ${
                hasChanges && !success
                  ? 'bg-blue-600 text-white hover:bg-blue-700'
                  : 'bg-nkz-surface-sunken text-nkz-text-muted cursor-not-allowed'
              }`}
            >
              {isLoading && <Loader2 className="w-4 h-4 animate-spin" />}
              {success ? t('entities.assets.assign.saved') : t('entities.assets.assign.save')}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default AssetRelationshipModal;

