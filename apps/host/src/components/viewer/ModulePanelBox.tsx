// =============================================================================
// Module Panel Box — one module's widgets in the viewer's context panel
// =============================================================================
// Every module gets one way to be hidden, next to what it shows. A module whose
// frame paints its own header takes the control there (SlotChromeContext, from
// the shared viewer kit). When no frame claims it, this box paints a thin header
// of its own — but only once the module's widgets have finished loading, so a
// header never appears just to be replaced.

import React, { useCallback, useContext, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Eye } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { SlotChromeContext, type SlotChromeValue } from '@nekazari/viewer-kit';
import type { ModuleDefinition } from '@/context/ModuleContext';
import { useSlotRegistry } from '@/context/SlotRegistry';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { ModuleIcon } from '@/components/ModuleIcon';
import { HIDDEN_MODULES_TOGGLE_ID, SettleContext } from './modulePanelSettle';

/**
 * Rendered right after a widget, inside the same loading boundary: it mounts in
 * the same commit as the widget, after the widget's own frame has claimed, and
 * goes away with it when the widget suspends again.
 */
export const ModulePanelSettled: React.FC = () => {
    const settle = useContext(SettleContext);
    useLayoutEffect(() => settle?.(), [settle]);
    return null;
};

type Claimer = (show: boolean) => void;

export const ModulePanelBox: React.FC<{ module: ModuleDefinition; children: React.ReactNode }> = ({ module, children }) => {
    const { t, language } = useI18n();
    const { toggleModule } = useSlotRegistry();
    const name = moduleLabel(module, language);
    const hideLabel = t('viewer.modulesSection.hide', { module: name });

    // Widgets on screen, and frames that paint their own header.
    const [settledCount, setSettledCount] = useState(0);
    const [claimed, setClaimed] = useState(false);
    const claimers = useRef<Claimer[]>([]);

    const settle = useCallback(() => {
        setSettledCount(n => n + 1);
        return () => setSettledCount(n => n - 1);
    }, []);

    // The registry hands out a new toggle on every change; the offer must not change with it.
    const toggleRef = useRef(toggleModule);
    toggleRef.current = toggleModule;
    const onHide = useCallback(() => {
        toggleRef.current(module.id);
        // The control that had focus is gone: move it to where the module can be brought back.
        setTimeout(() => document.getElementById(HIDDEN_MODULES_TOGGLE_ID)?.focus(), 0);
    }, [module.id]);

    const claim = useCallback((setShowEye: Claimer) => {
        claimers.current.push(setShowEye);
        const first = claimers.current[0] === setShowEye;
        setShowEye(first);
        if (first) setClaimed(true);
        return () => {
            const wasFirst = claimers.current[0] === setShowEye;
            claimers.current = claimers.current.filter(c => c !== setShowEye);
            if (claimers.current.length === 0) setClaimed(false);
            else if (wasFirst) claimers.current[0](true);
        };
    }, []);

    const chrome = useMemo<SlotChromeValue>(() => ({ onHide, hideLabel, claim }), [onHide, hideLabel, claim]);

    return (
        // A module that renders nothing (no selection, another entity type) takes no room and gets no header.
        <div data-module-box={module.id} className="flex flex-col gap-1 has-[>[data-module-content]:empty]:hidden">
            {settledCount > 0 && !claimed && (
                <div className="flex items-center gap-2 px-2">
                    <ModuleIcon module={module} variant="inline" />
                    <span className="flex-1 min-w-0 truncate text-sm text-nkz-text-secondary">{name}</span>
                    <Button variant="ghost"
                        type="button"
                        onClick={onHide}
                        aria-label={hideLabel}
                        className="p-1 rounded text-nkz-text-muted hover:text-nkz-text-primary"
                    >
                        <Eye className="w-4 h-4" />
                    </Button>
                </div>
            )}
            <div data-module-content="" className="flex flex-col gap-3">
                <SlotChromeContext.Provider value={chrome}>
                    <SettleContext.Provider value={settle}>{children}</SettleContext.Provider>
                </SlotChromeContext.Provider>
            </div>
        </div>
    );
};

export default ModulePanelBox;
