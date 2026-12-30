// =============================================================================
// Viewer Modules Section — what each module shows, at the top of the right panel
// =============================================================================
// Each module that contributes widgets to the viewer gets a show/hide control
// for the whole module (map layers and panels alike). It is an eye, not a switch:
// a switch is what turns a service on for a parcel. Modules with a
// layer-toggle widget can be expanded to show their own layer options.
// Per-parcel backend activation is a different concept and lives in the
// parcel details ("parcel services").

import React, { useEffect, useState } from 'react';
import { ChevronDown, ChevronRight, Eye, EyeOff } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { LayerMenuRowEmbeddedContext } from '@nekazari/module-kit';
import { useModules, type ModuleDefinition } from '@/context/ModuleContext';
import { useSlotRegistry } from '@/context/SlotRegistry';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { SlotRenderer } from '@/components/SlotRenderer';
import { ModuleIcon } from '@/components/ModuleIcon';

const OPEN_STORAGE_KEY = 'nkz.viewer.modulesSection.open';

const hasViewerWidgets = (m: ModuleDefinition): boolean =>
    !!m.viewerSlots &&
    Object.entries(m.viewerSlots).some(([key, list]) => key !== 'moduleProvider' && Array.isArray(list) && list.length > 0);

const hasLayerOptions = (m: ModuleDefinition): boolean =>
    (m.viewerSlots?.['layer-toggle']?.length ?? 0) > 0;

const ModuleRow: React.FC<{ module: ModuleDefinition }> = ({ module }) => {
    const { t, language } = useI18n();
    const { isModuleActive, toggleModule } = useSlotRegistry();
    const [expanded, setExpanded] = useState(false);
    const active = isModuleActive(module.id);
    const name = moduleLabel(module, language);
    const canExpand = active && hasLayerOptions(module);

    return (
        <div className="rounded-lg hover:bg-nkz-surface-sunken">
            <div className="flex items-center gap-2 px-2 py-1.5">
                <ModuleIcon module={module} variant="inline" />
                <span className={`flex-1 min-w-0 truncate text-sm ${active ? 'text-nkz-text-secondary' : 'text-nkz-text-muted'}`}>
                    {name}
                </span>
                <Button variant="ghost"
                    type="button"
                    onClick={() => toggleModule(module.id)}
                    aria-label={t(active ? 'viewer.modulesSection.hide' : 'viewer.modulesSection.show', { module: name })}
                    className="p-1 rounded text-nkz-text-muted hover:text-nkz-text-primary"
                >
                    {active ? <Eye className="w-4 h-4" /> : <EyeOff className="w-4 h-4" />}
                </Button>
                {canExpand && (
                    <Button variant="ghost"
                        type="button"
                        onClick={() => setExpanded(v => !v)}
                        aria-expanded={expanded}
                        aria-label={t('viewer.modulesSection.options')}
                        className="p-1 rounded text-nkz-text-muted hover:text-nkz-text-primary"
                    >
                        {expanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                    </Button>
                )}
            </div>
            {canExpand && expanded && (
                <div className="px-2 pb-2">
                    <LayerMenuRowEmbeddedContext.Provider value={true}>
                        <SlotRenderer slot="layer-toggle" moduleId={module.id} inline />
                    </LayerMenuRowEmbeddedContext.Provider>
                </div>
            )}
        </div>
    );
};

const readOpen = (): boolean => {
    try {
        return localStorage.getItem(OPEN_STORAGE_KEY) !== 'false';
    } catch {
        return true;
    }
};

export const ViewerModulesSection: React.FC = () => {
    const { t } = useI18n();
    const { modules } = useModules();
    const [open, setOpen] = useState<boolean>(readOpen);

    useEffect(() => {
        try {
            localStorage.setItem(OPEN_STORAGE_KEY, String(open));
        } catch {
            /* private mode or quota */
        }
    }, [open]);

    const rows = modules.filter(m => m.id !== 'core' && hasViewerWidgets(m));
    if (rows.length === 0) return null;

    return (
        <section className="mb-3 rounded-lg border border-nkz-border">
            <Button variant="ghost"
                type="button"
                onClick={() => setOpen(v => !v)}
                aria-expanded={open}
                aria-label={t('viewer.modulesSection.title')}
                className="w-full px-3 py-2 flex items-center justify-between text-nkz-text-muted hover:text-nkz-text-primary"
            >
                <span className="text-xs font-semibold uppercase tracking-wider">{t('viewer.modulesSection.title')}</span>
                {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            </Button>
            {open && (
                <div className="px-1 pb-2">
                    {rows.map(m => <ModuleRow key={m.id} module={m} />)}
                </div>
            )}
        </section>
    );
};

export default ViewerModulesSection;
