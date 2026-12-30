// =============================================================================
// Module Panel Box — one module's widgets in the viewer's context panel
// =============================================================================
// Every module gets one way to be hidden, next to what it shows. A module whose
// frame paints its own header takes the control there (SlotChromeContext, from
// the shared viewer kit). When no frame claims it, this box paints a thin header
// of its own — but only once the module's widgets have finished loading, so a
// header never appears just to be replaced.

import React, { createContext, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Eye } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { SlotChromeContext, type SlotChromeValue } from '@nekazari/viewer-kit';
import type { ModuleDefinition } from '@/context/ModuleContext';
import { useSlotRegistry } from '@/context/SlotRegistry';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { ModuleIcon } from '@/components/ModuleIcon';

/** Lets a loaded widget tell its box that loading is over. */
const SettleContext = createContext<(() => void) | null>(null);

/**
 * Rendered right after a widget, inside the same loading boundary: it mounts in
 * the same commit as the widget, after the widget's own frame has claimed.
 */
export const ModulePanelSettled: React.FC = () => {
    const settle = useContext(SettleContext);
    useLayoutEffect(() => {
        settle?.();
    }, [settle]);
    return null;
};

export const ModulePanelBox: React.FC<{ module: ModuleDefinition; children: React.ReactNode }> = ({ module, children }) => {
    const { t, language } = useI18n();
    const { toggleModule } = useSlotRegistry();
    const name = moduleLabel(module, language);
    const hideLabel = t('viewer.modulesSection.hide', { module: name });

    const [settled, setSettled] = useState(false);
    const [claimed, setClaimed] = useState(false);
    const owner = useRef<symbol | null>(null);

    const settle = useCallback(() => setSettled(true), []);
    const onHide = useCallback(() => toggleModule(module.id), [toggleModule, module.id]);

    const chrome = useMemo<SlotChromeValue>(() => ({
        onHide,
        hideLabel,
        claim: () => {
            const id = Symbol(module.id);
            const showEye = owner.current === null;
            if (showEye) {
                owner.current = id;
                setClaimed(true);
            }
            return {
                showEye,
                release: () => {
                    if (owner.current !== id) return;
                    owner.current = null;
                    setClaimed(false);
                },
            };
        },
    }), [onHide, hideLabel, module.id]);

    return (
        // A module that renders nothing (no selection, another entity type) takes no room and gets no header.
        <div data-module-box={module.id} className="flex flex-col gap-1 has-[>[data-module-content]:empty]:hidden">
            {settled && !claimed && (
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
