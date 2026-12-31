// =============================================================================
// Hidden Modules Row — at the end of the viewer's context panel
// =============================================================================
// A module hidden from its own header leaves the panel; this row is where it is
// found again, next to where it used to be. It counts every hidden module with
// a panel: whether a hidden module would show something for the current
// selection cannot be known without mounting it.

import React, { useState } from 'react';
import { ChevronDown, ChevronRight, EyeOff } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useModules, type ModuleDefinition } from '@/context/ModuleContext';
import { useSlotRegistry } from '@/context/SlotRegistry';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { ModuleIcon } from '@/components/ModuleIcon';
import { HIDDEN_MODULES_TOGGLE_ID } from './modulePanelSettle';

const LIST_ID = `${HIDDEN_MODULES_TOGGLE_ID}-list`;

const hasPanelWidgets = (m: ModuleDefinition): boolean => (m.viewerSlots?.['context-panel']?.length ?? 0) > 0;

export const HiddenModulesRow: React.FC = () => {
    const { t, language } = useI18n();
    const { modules } = useModules();
    const { isModuleActive, toggleModule } = useSlotRegistry();
    const [open, setOpen] = useState(false);

    const hidden = modules.filter(m => m.id !== 'core' && hasPanelWidgets(m) && !isModuleActive(m.id));
    if (hidden.length === 0) return null;

    return (
        <section className="mt-3 rounded-lg border border-nkz-border">
            <Button variant="ghost"
                type="button"
                id={HIDDEN_MODULES_TOGGLE_ID}
                onClick={() => setOpen(v => !v)}
                aria-expanded={open}
                aria-controls={LIST_ID}
                className="w-full px-3 py-2 flex items-center justify-between text-nkz-text-muted hover:text-nkz-text-primary"
            >
                <span className="text-sm">{t('viewer.modulesSection.hidden', { n: String(hidden.length) })}</span>
                {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            </Button>
            {open && (
                <div id={LIST_ID} className="px-1 pb-2">
                    {hidden.map(m => {
                        const name = moduleLabel(m, language);
                        return (
                            <div key={m.id} className="flex items-center gap-2 px-2 py-1.5">
                                <ModuleIcon module={m} variant="inline" />
                                <span className="flex-1 min-w-0 truncate text-sm text-nkz-text-muted">{name}</span>
                                <Button variant="ghost"
                                    type="button"
                                    onClick={() => toggleModule(m.id)}
                                    aria-label={t('viewer.modulesSection.show', { module: name })}
                                    className="p-1 rounded text-nkz-text-muted hover:text-nkz-text-primary"
                                >
                                    <EyeOff className="w-4 h-4" />
                                </Button>
                            </div>
                        );
                    })}
                </div>
            )}
        </section>
    );
};

export default HiddenModulesRow;
