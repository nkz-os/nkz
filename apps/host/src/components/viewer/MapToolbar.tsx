// =============================================================================
// Map Toolbar - Contextual Floating Toolbar for Map Interaction Modes
// =============================================================================
// Displays a floating toolbar at the top center of the map when in drawing/editing modes.
// Provides actions specific to the current map mode (Accept, Cancel, Undo, etc.)

import React from 'react';
import { useViewer, MapMode } from '@/context/ViewerContext';
import { useI18n } from '@/context/I18nContext';
import { CheckCircle2, X, Undo2, Eraser } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';

interface MapToolbarProps {
    /** Callback when user accepts (completes) the current operation */
    onAccept?: () => void;
    /** Callback when user cancels the current operation */
    onCancel?: () => void;
    /** Callback when user wants to undo last action */
    onUndo?: () => void;
    /** Callback when user wants to clear current drawing */
    onClear?: () => void;
    /** Additional mode-specific actions */
    customActions?: React.ReactNode;
}

export const MapToolbar: React.FC<MapToolbarProps> = ({
    onAccept,
    onCancel,
    onUndo,
    onClear,
    customActions,
}) => {
    const { mapMode, resetMapMode, isFocusMode } = useViewer();
    const { t } = useI18n();

    // Only show toolbar when not in VIEW mode and not in focus mode
    // Focus mode: drawing/editing tools are hidden because they don't make sense
    // in the isolated parcel view
    // MODULE_PICK: the module that holds the map shows its own bar and its own way out.
    if (mapMode === 'VIEW' || mapMode === 'MODULE_PICK' || isFocusMode) {
        return null;
    }

    const handleCancel = () => {
        if (onCancel) {
            onCancel();
        }
        resetMapMode();
    };

    const getModeLabel = (mode: MapMode): string => {
        switch (mode) {
            case 'DRAW_PARCEL':
                return t('viewer.mapmode.draw_parcel');
            case 'SELECT_CADASTRAL':
                return t('viewer.mapmode.select_cadastral');
            case 'EDIT_GEOMETRY':
                return t('viewer.mapmode.edit_geometry');
            case 'ZONING':
                return t('viewer.mapmode.zoning');
            default:
                return t('viewer.mapmode.active_badge');
        }
    };

    const getModeInstructions = (mode: MapMode): string => {
        switch (mode) {
            case 'DRAW_PARCEL':
                return t('viewer.drawing.parcel_instructions');
            case 'SELECT_CADASTRAL':
                return t('viewer.drawing.cadastral_instructions');
            case 'EDIT_GEOMETRY':
                return t('viewer.drawing.edit_instructions');
            case 'ZONING':
                return t('viewer.drawing.zoning_instructions');
            default:
                return '';
        }
    };

    return (
        <div className="absolute top-24 left-1/2 transform -translate-x-1/2 z-50">
            <div className="bg-nkz-surface border border-nkz-border rounded-xl shadow-xl px-4 py-3 flex items-center gap-3 min-w-[400px]">
                {/* Mode Label */}
                <div className="flex-1">
                    <div className="font-semibold text-nkz-text-primary text-sm">
                        {getModeLabel(mapMode)}
                    </div>
                    <div className="text-xs text-nkz-text-muted mt-0.5">
                        {getModeInstructions(mapMode)}
                    </div>
                </div>

                {/* Actions */}
                <div className="flex items-center gap-2 border-l border-nkz-border pl-3">
                    {/* Undo */}
                    {onUndo && mapMode === 'DRAW_PARCEL' && (
                        <Button variant="ghost"
                            onClick={onUndo}
                            className="p-2 rounded-lg hover:bg-nkz-surface-sunken transition-colors text-nkz-text-secondary hover:text-nkz-text-primary"
                            title={t('viewer.toolbar.undo_title')}
                        >
                            <Undo2 className="w-4 h-4" />
                        </Button>
                    )}

                    {/* Clear */}
                    {onClear && mapMode === 'DRAW_PARCEL' && (
                        <Button variant="ghost"
                            onClick={onClear}
                            className="p-2 rounded-lg hover:bg-nkz-surface-sunken transition-colors text-nkz-text-secondary hover:text-nkz-text-primary"
                            title={t('viewer.toolbar.clear_title')}
                        >
                            <Eraser className="w-4 h-4" />
                        </Button>
                    )}

                    {/* Custom Actions */}
                    {customActions}

                    {/* Accept */}
                    {onAccept && (
                        <Button
                            onClick={onAccept}
                            className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition-colors flex items-center gap-2 font-medium"
                            title={t('viewer.toolbar.accept')}
                        >
                            <CheckCircle2 className="w-4 h-4" />
                            {t('viewer.toolbar.accept')}
                        </Button>
                    )}

                    {/* Cancel */}
                    <Button
                        onClick={handleCancel}
                        className="px-4 py-2 bg-nkz-surface-sunken text-nkz-text-secondary rounded-lg hover:bg-nkz-border transition-colors flex items-center gap-2 font-medium"
                        title={t('cancel')}
                    >
                        <X className="w-4 h-4" />
                        {t('cancel')}
                    </Button>
                </div>
            </div>
        </div>
    );
};
