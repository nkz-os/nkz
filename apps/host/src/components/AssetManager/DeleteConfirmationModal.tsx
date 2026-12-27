// =============================================================================
// Delete Confirmation Modal - Secure Entity Deletion
// =============================================================================
// Professional deletion confirmation modal with dependency checking.
// Prevents accidental deletions and shows dependencies before allowing deletion.

import React, { useState, useEffect } from 'react';
import {
/* eslint-disable @typescript-eslint/no-explicit-any */
  X,
  AlertTriangle,
  Loader2,
  Trash2,
  AlertCircle,
} from 'lucide-react';
import { UnifiedAsset } from '@/types/assets';
import { EntityDependency } from '@/hooks/useEntityDependencies';
import { Button, Input } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

// =============================================================================
// Types
// =============================================================================

export interface DeleteConfirmationModalProps {
  /** Entities to delete */
  entities: UnifiedAsset[];
  /** Dependencies found (if any) */
  dependencies?: EntityDependency[];
  /** Whether dependencies block deletion */
  isBlockedByDependencies?: boolean;
  /** Loading state for dependency check */
  isCheckingDependencies?: boolean;
  /** Callback when deletion is confirmed */
  onConfirm: () => Promise<void>;
  /** Callback when modal is closed */
  onCancel: () => void;
  /** Whether modal is open */
  isOpen: boolean;
}

/** Placeholder swapped for the confirmation word, so the word can be set in bold inside its sentence. */
const WORD_SLOT = '\u0000';

// =============================================================================
// Component
// =============================================================================

export const DeleteConfirmationModal: React.FC<DeleteConfirmationModalProps> = ({
  entities,
  dependencies = [],
  isBlockedByDependencies = false,
  isCheckingDependencies = false,
  onConfirm,
  onCancel,
  isOpen,
}) => {
  const { t } = useI18n();
  const confirmWord = t('delete_dialog.confirm_word');
  const [confirmText, setConfirmText] = useState('');
  const [isDeleting, setIsDeleting] = useState(false);

  // Reset state when modal opens/closes
  useEffect(() => {
    if (isOpen) {
      setConfirmText('');
      setIsDeleting(false);
    }
  }, [isOpen]);

  const isWordTyped = confirmText === confirmWord;

  const handleConfirm = async () => {
    if (!isWordTyped || isBlockedByDependencies) return;
    
    setIsDeleting(true);
    try {
      await onConfirm();
      // Modal will be closed by parent after success
    } catch (error) {
      // Error handling is done by parent
      setIsDeleting(false);
    }
  };

  const handleCancel = () => {
    if (!isDeleting) {
      onCancel();
    }
  };

  // Close on Escape key
  useEffect(() => {
    if (!isOpen) return;
    
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !isDeleting) {
        onCancel();
      }
    };
    
    document.addEventListener('keydown', handleEscape);
    return () => document.removeEventListener('keydown', handleEscape);
  }, [isOpen, isDeleting, onCancel]);

  if (!isOpen) return null;

  const isConfirmEnabled = 
    isWordTyped && 
    !isBlockedByDependencies && 
    !isDeleting &&
    !isCheckingDependencies;

  const entityCount = entities.length;
  const confirmLabel = t('delete_dialog.type_to_confirm', { word: WORD_SLOT }).split(WORD_SLOT);
  const hasDependencies = dependencies.length > 0;

  return (
    <div
      className="fixed inset-0 z-[9998] flex items-center justify-center bg-black/60"
      onClick={handleCancel}
    >
      <div
        className="bg-nkz-surface rounded-lg shadow-2xl max-w-2xl w-full mx-4 max-h-[90vh] flex flex-col"
        onClick={((e: any) => e.stopPropagation()) as any}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-6 border-b border-nkz-border">
          <div className="flex items-center gap-3">
            <div className={`p-2 rounded-lg ${
              isBlockedByDependencies 
                ? 'bg-nkz-danger-soft' 
                : 'bg-orange-100'
            }`}>
              {isBlockedByDependencies ? (
                <AlertCircle className="w-5 h-5 text-nkz-danger-strong" />
              ) : (
                <AlertTriangle className="w-5 h-5 text-orange-600" />
              )}
            </div>
            <div>
              <h3 className="text-lg font-semibold text-nkz-text-primary">
                {isBlockedByDependencies
                  ? t('delete_dialog.title_blocked')
                  : t('delete_dialog.title_confirm')
                }
              </h3>
              <p className="text-sm text-nkz-muted mt-0.5">
                {t('delete_dialog.irreversible')}
              </p>
            </div>
          </div>
          {!isDeleting && (
            <Button variant="ghost"
              onClick={handleCancel}
              className="p-1 rounded-lg hover:bg-nkz-bg-secondary text-nkz-muted hover:text-nkz-text-secondary transition-colors"
              aria-label={t('close')}
            >
              <X className="w-5 h-5" />
            </Button>
          )}
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6">
          {/* Dependency Warning (if blocked) */}
          {isBlockedByDependencies && hasDependencies && (
            <div className="mb-6 p-4 bg-nkz-danger-soft border border-nkz-danger/30 rounded-lg">
              <div className="flex items-start gap-3">
                <AlertCircle className="w-5 h-5 text-nkz-danger-strong flex-shrink-0 mt-0.5" />
                <div className="flex-1">
                  <h4 className="font-medium text-nkz-danger-strong mb-2">
                    {t('delete_dialog.deps_found_title')}
                  </h4>
                  <p className="text-sm text-nkz-danger-strong mb-3">
                    {t('delete_dialog.deps_found_intro')}
                  </p>
                  <ul className="space-y-2">
                    {dependencies.map((dep, idx) => (
                      <li key={idx} className="text-sm text-nkz-danger-strong">
                        <span className="font-medium">{dep.entityName}</span>
                        {': '}
                        <span className="font-semibold">
                          {t('delete_dialog.dep_count', { count: dep.dependentCount, type: dep.dependentType })}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <p className="text-sm text-nkz-danger-strong mt-3 font-medium">
                    {t('delete_dialog.deps_blocked_hint')}
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* Dependency Info (if not blocked but has dependencies) */}
          {!isBlockedByDependencies && hasDependencies && (
            <div className="mb-6 p-4 bg-nkz-warning-soft border border-nkz-warning/30 rounded-lg">
              <div className="flex items-start gap-3">
                <AlertTriangle className="w-5 h-5 text-nkz-warning flex-shrink-0 mt-0.5" />
                <div className="flex-1">
                  <h4 className="font-medium text-nkz-warning-strong mb-2">
                    {t('delete_dialog.deps_info_title')}
                  </h4>
                  <p className="text-sm text-nkz-warning-strong">
                    {t('delete_dialog.deps_info_text')}
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* Entities List */}
          <div className="mb-6">
            <p className="text-sm text-nkz-text-secondary mb-3">
              {t('delete_dialog.about_to_delete', { count: entityCount })}
            </p>
            <div className="max-h-60 overflow-y-auto border border-nkz-border rounded-lg">
              <ul className="divide-y divide-nkz-border">
                {entities.slice(0, 10).map((entity) => (
                  <li key={entity.id} className="p-3 hover:bg-nkz-bg-secondary">
                    <div className="flex items-center justify-between">
                      <div className="flex-1 min-w-0">
                        <div className="font-medium text-nkz-text-primary truncate">
                          {entity.name}
                        </div>
                        <div className="text-xs text-nkz-muted mt-0.5">
                          {entity.type} {entity.municipality && `• ${entity.municipality}`}
                        </div>
                      </div>
                    </div>
                  </li>
                ))}
                {entities.length > 10 && (
                  <li className="p-3 text-sm text-nkz-muted italic bg-nkz-bg-secondary">
                    {t('delete_dialog.and_more', { count: entities.length - 10 })}
                  </li>
                )}
              </ul>
            </div>
          </div>

          {/* Confirmation Input (only if not blocked) */}
          {!isBlockedByDependencies && (
            <div>
              <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                {confirmLabel[0]}
                <strong className="text-nkz-danger-strong">{confirmWord}</strong>
                {confirmLabel[1] ?? ''}
              </label>
              <Input
                type="text"
                value={confirmText}
                onChange={(e: any) => setConfirmText(e.target.value)}
                onKeyDown={(e: any) => {
                  if (e.key === 'Enter' && isConfirmEnabled) {
                    handleConfirm();
                  }
                }}
                disabled={isDeleting || isCheckingDependencies}
                className="w-full px-4 py-2.5 border border-nkz-border rounded-lg focus:outline-none focus:ring-2 focus:ring-red-500/20 focus:border-red-500 disabled:bg-nkz-bg-secondary disabled:cursor-not-allowed font-mono"
                placeholder={confirmWord}
                autoFocus
              />
            </div>
          )}

          {/* Loading State for Dependency Check */}
          {isCheckingDependencies && (
            <div className="flex items-center justify-center py-4 gap-2 text-sm text-nkz-text-secondary">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>{t('delete_dialog.checking')}</span>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-3 p-6 border-t border-nkz-border bg-nkz-bg-secondary">
          <Button
            onClick={handleCancel}
            disabled={isDeleting || isCheckingDependencies}
            className="px-4 py-2 text-nkz-text-secondary bg-nkz-surface border border-nkz-border rounded-lg hover:bg-nkz-bg-secondary disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {t('cancel')}
          </Button>
          <Button variant="ghost"
            onClick={handleConfirm}
            disabled={!isConfirmEnabled}
            className={`px-4 py-2 rounded-lg font-medium transition-colors flex items-center gap-2 ${
              isConfirmEnabled
                ? 'bg-red-600 text-white hover:bg-red-700'
                : 'bg-nkz-border text-nkz-muted cursor-not-allowed'
            }`}
          >
            {isDeleting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                {t('delete_dialog.deleting')}
              </>
            ) : (
              <>
                <Trash2 className="w-4 h-4" />
                {t('delete')}
              </>
            )}
          </Button>
        </div>
      </div>
    </div>
  );
};


