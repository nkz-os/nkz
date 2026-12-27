import React, { useState, useEffect } from 'react';
import { X, Loader2, Save } from 'lucide-react';
import { useI18n } from '@/context/I18nContext';
import api, { invalidateEntityCache } from '@/services/api';
import { parcelApi } from '@/services/parcelApi';
import { EntityEditorProvider } from './EntityEditorContext';
import { BasicAttributes } from './sections/BasicAttributes';
import { GeometrySection } from './sections/GeometrySection';
import { KinematicSection } from './sections/KinematicSection';
import { RelationshipSection } from './sections/RelationshipSection';
import { VisualSection } from './sections/VisualSection';
import { AdditionalAttributes } from './sections/AdditionalAttributes';
import { useEntityEditor } from './EntityEditorContext';
import { planEditorSave } from './saveOperations';
import { announceEntitySaved, openEntityEditor } from './events';
import type { EditorSaveOperation } from './saveOperations';
import { logger } from '@/utils/logger';
import { failureMessage, failureReason, failureText, type FailureReason } from '@/utils/requestFailure';
import type { EntityEditorProps } from './types';
import type { NGSAttribute } from '@/types/ngsi-ld';
import { Button } from '@nekazari/ui-kit';

/* eslint-disable @typescript-eslint/no-explicit-any */
function buildAttributeKeys(entity: any): Record<string, NGSAttribute> {
  const attrs: Record<string, NGSAttribute> = {};
  for (const [key, val] of Object.entries(entity)) {
    if (['id', 'type', '@context'].includes(key)) continue;
    if (val && typeof val === 'object' && 'type' in val) {
      attrs[key] = val as NGSAttribute;
    }
  }
  return attrs;
}

async function applyOperation(entityId: string, operation: EditorSaveOperation): Promise<void> {
  if (operation.kind === 'merge') {
    await api.mergeSDMEntity(entityId, operation.fragment);
    return;
  }
  try {
    await api.deleteSDMEntityAttribute(entityId, operation.attribute);
  } catch (err: any) {
    // Already absent: the removal is done.
    if (err?.response?.status !== 404) throw err;
  }
}

/** Parcels are written only by entity-manager, so their changes go there in one call. */
async function saveParcel(entityId: string, operations: EditorSaveOperation[]): Promise<void> {
  const attributes: Record<string, NGSAttribute> = {};
  const remove: string[] = [];
  for (const operation of operations) {
    if (operation.kind === 'merge') Object.assign(attributes, operation.fragment);
    else remove.push(operation.attribute);
  }
  await parcelApi.updateParcelAttributes(entityId, attributes, remove);
}

const EditorContent: React.FC<{ onClose: () => void; onSuccess?: () => void }> = ({ onClose, onSuccess }) => {
  const { t } = useI18n();
  const { formState, hasChanges, entityType, entityId } = useEntityEditor();
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [confirmClose, setConfirmClose] = useState(false);

  const handleClose = () => {
    if (hasChanges && !confirmClose) {
      setConfirmClose(true);
      return;
    }
    onClose();
  };

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const operations = planEditorSave(formState);
      if (entityType === 'AgriParcel') {
        await saveParcel(entityId, operations);
      } else {
        for (const operation of operations) {
          await applyOperation(entityId, operation);
        }
      }
      invalidateEntityCache(entityType, entityId);
      announceEntitySaved(entityId, entityType);
      onSuccess?.();
      onClose();
    } catch (err: any) {
      logger.error('[EntityEditor] Save failed:', err);
      // A change the server refuses comes with its reason (a parcel keeps its geometry…): the user needs it.
      setSaveError(failureMessage(t, err, t('editor.save_error'), { withStatedReason: true }));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="bg-nkz-surface rounded-2xl shadow-2xl w-full max-w-2xl max-h-[90vh] flex flex-col mx-4">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b">
          <div>
            <h2 className="text-lg font-bold text-nkz-text-primary">
              {t('editor.title') || 'Editar entidad'}
            </h2>
            <p className="text-xs text-nkz-muted">{entityType} &mdash; {entityId.split(':').pop()}</p>
          </div>
          <Button variant="ghost" onClick={handleClose} className="p-1 text-nkz-muted hover:text-nkz-text-primary">
            <X className="w-5 h-5" />
          </Button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3">
          {saveError && (
            <div className="p-3 bg-nkz-danger-soft border border-nkz-danger/30 rounded-lg text-sm text-nkz-danger-strong">{saveError}</div>
          )}

          <BasicAttributes />
          <KinematicSection />
          <GeometrySection />
          <RelationshipSection />
          <VisualSection />
          <AdditionalAttributes />
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between px-6 py-4 border-t bg-nkz-bg-secondary rounded-b-2xl">
          <div>
            {hasChanges && (
              <span className="text-xs text-nkz-warning-strong">
                {t('editor.unsaved_changes') || 'Cambios sin guardar'}
              </span>
            )}
          </div>
          <div className="flex gap-3">
            <Button variant="ghost"
              onClick={handleClose}
              className="px-4 py-2 text-sm text-nkz-text-secondary hover:bg-nkz-surface-sunken rounded-lg transition"
            >
              {confirmClose ? (t('editor.confirm_discard') || '¿Descartar cambios?') : (t('common.cancel') || 'Cancelar')}
            </Button>
            <Button
              onClick={handleSave}
              disabled={!hasChanges || saving}
              className="px-4 py-2 text-sm bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition flex items-center gap-2"
            >
              {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
              {t('common.save') || 'Guardar'}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
};

export const EntityEditorModal: React.FC<EntityEditorProps> = ({ entityId, entityType, isOpen, onClose, onSuccess }) => {
  const [entity, setEntity] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const { t } = useI18n();
  const [fetchError, setFetchError] = useState<FailureReason | null>(null);

  useEffect(() => {
    if (!isOpen || !entityId) return;
    let cancelled = false;
    setLoading(true);
    setFetchError(null);
    (async () => {
      try {
        const data = await api.getSDMEntityInstance(entityType, entityId);
        if (!cancelled) setEntity(data);
      } catch (err: any) {
        logger.error('[EntityEditor] Load failed:', err);
        if (!cancelled) setFetchError(failureReason(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [isOpen, entityId, entityType]);

  useEffect(() => {
    if (!isOpen) setEntity(null);
  }, [isOpen]);

  if (!isOpen) return null;

  // The provider takes its initial state on mount, so it mounts only with the entity.
  return (
    <>
      {loading || (!entity && !fetchError) ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="bg-nkz-surface rounded-2xl p-8 text-center">
            <Loader2 className="w-8 h-8 animate-spin text-nkz-info mx-auto mb-4" />
            <p className="text-nkz-text-secondary">Cargando entidad...</p>
          </div>
        </div>
      ) : fetchError ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="bg-nkz-surface rounded-2xl p-8 text-center max-w-md">
            <p role="alert" className="text-nkz-danger-strong font-medium text-sm">{failureText(t, t('editor.load_error'), fetchError)}</p>
            <Button onClick={onClose} className="mt-4 px-4 py-2 bg-nkz-surface-sunken text-nkz-text-primary rounded-lg text-sm">{t('close')}</Button>
          </div>
        </div>
      ) : (
        <EntityEditorProvider key={entity.id ?? entityId} entityId={entityId} entityType={entityType} initialAttributes={buildAttributeKeys(entity)}>
          <EditorContent onClose={onClose} onSuccess={onSuccess} />
        </EntityEditorProvider>
      )}
    </>
  );
};

export { initEntityEditorListener, onEntitySaved, openEntityEditor } from './events';
export type { EditorEventDetail } from './events';

// Expose globally for SDK access
if (typeof window !== 'undefined') {
  (window as any).__NKZ__OPEN_ENTITY_EDITOR__ = openEntityEditor;
}
