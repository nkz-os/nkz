// =============================================================================
// Parcel Modules Panel - Per-parcel module activation (list + toggle + status)
// =============================================================================
// Lets a TenantAdmin/PlatformAdmin activate/deactivate the tenant's installed
// modules for a specific parcel. Backed by entity-manager's parcel_activation
// state machine: GET/POST /api/entities/parcels/{id}/modules[/{moduleId}/activate|deactivate].
import { logger } from '@/utils/logger';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Layers, ChevronDown, ChevronUp } from 'lucide-react';
import { Badge, Button, ListRow, SettingsList, SettingsItem, Switch, Spinner, Tooltip } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { useToastContext } from '@/context/ToastContext';
import { useModules } from '@/context/ModuleContext';
import { useAuth } from '@/context/KeycloakAuthContext';
import { parcelApi, type ParcelModuleActivation } from '@/services/parcelApi';

interface ParcelModulesPanelProps {
    parcelId: string;
}

type SetupStatus = ParcelModuleActivation['setup_status'];
// Mirrors ui-kit's internal BadgeIntent union (not exported by the package).
type StatusBadgeIntent = 'default' | 'positive' | 'warning' | 'negative' | 'info';

const STATUS_INTENT: Record<SetupStatus, StatusBadgeIntent> = {
    ok: 'positive',
    pending: 'warning',
    error: 'negative',
};

export const ParcelModulesPanel: React.FC<ParcelModulesPanelProps> = ({ parcelId }) => {
    const { t, language } = useI18n();
    const toast = useToastContext();
    const { modules } = useModules();
    const { hasAnyRole } = useAuth();
    // Backend (entity-manager) rejects activate/deactivate for other roles with 403.
    const canManage = hasAnyRole(['PlatformAdmin', 'TenantAdmin']);

    // What was loaded is kept with the parcel it belongs to: another parcel starts empty.
    const [loaded, setLoaded] = useState<{ parcelId: string; byModule: Record<string, ParcelModuleActivation> } | null>(null);
    const activations = loaded?.parcelId === parcelId ? loaded.byModule : {};
    const [loading, setLoading] = useState(true);
    const [loadError, setLoadError] = useState(false);
    const [collapsed, setCollapsed] = useState(false);
    // A change in progress belongs to the parcel it was asked for.
    const [busy, setBusy] = useState<{ parcelId: string; moduleId: string } | null>(null);
    // The parcel on screen and its latest load: an answer for anything else is dropped,
    // so one parcel never shows the state of another.
    const shownParcel = useRef(parcelId);
    const latestLoad = useRef(0);

    // Only tenant-installed modules that declare a setup_parcel_url support
    // per-parcel activation (contract: entity-manager parcel_activation.dispatch_to_module).
    const activatableModules = modules.filter((m) => !!m.metadata?.setup_parcel_url);

    const loadActivations = useCallback(async () => {
        if (!parcelId || shownParcel.current !== parcelId) return;
        const load = ++latestLoad.current;
        const current = () => shownParcel.current === parcelId && latestLoad.current === load;
        setLoading(true);
        setLoadError(false);
        try {
            const rows = await parcelApi.getParcelModules(parcelId);
            if (!current()) return;
            const map: Record<string, ParcelModuleActivation> = {};
            rows.forEach((row) => { map[row.module_id] = row; });
            setLoaded({ parcelId, byModule: map });
        } catch (err) {
            logger.warn('[ParcelModulesPanel] Failed to load parcel modules:', err);
            if (current()) setLoadError(true);
        } finally {
            if (current()) setLoading(false);
        }
    }, [parcelId]);

    useEffect(() => {
        shownParcel.current = parcelId;
        loadActivations();
    }, [parcelId, loadActivations]);

    const handleToggle = async (moduleId: string, moduleLabel: string, nextEnabled: boolean) => {
        setBusy({ parcelId, moduleId });
        try {
            const result = nextEnabled
                ? await parcelApi.activateParcelModule(parcelId, moduleId)
                : await parcelApi.deactivateParcelModule(parcelId, moduleId);
            if (result?.setup_status === 'error') {
                toast.error(t('parcelModules.setupFailed', { module: moduleLabel }));
            }
        } catch (err: unknown) {
            logger.warn(`[ParcelModulesPanel] ${nextEnabled ? 'activate' : 'deactivate'} failed for ${moduleId}:`, err);
            // The body of the response stays in the log above.
            toast.error(t('parcelModules.setupFailed', { module: moduleLabel }));
        } finally {
            await loadActivations();
            setBusy((now) => (now?.parcelId === parcelId && now.moduleId === moduleId ? null : now));
        }
    };

    const statusLabel = (status: SetupStatus): string => {
        switch (status) {
            case 'ok': return t('parcelModules.statusOk');
            case 'pending': return t('parcelModules.statusPending');
            case 'error': return t('parcelModules.statusError');
            default: return status;
        }
    };

    return (
        <div className="bg-nkz-surface rounded-lg border border-nkz-border">
            {/* The heading holds the button, not the other way round: a button takes no heading inside. */}
            <h4 className="text-sm font-semibold text-nkz-text-primary">
                <ListRow
                    className="p-4 rounded-lg font-semibold"
                    aria-expanded={!collapsed}
                    onClick={() => setCollapsed((c) => !c)}
                    leading={<Layers className="w-4 h-4" />}
                    trailing={collapsed ? (
                        <ChevronDown className="w-4 h-4 text-nkz-text-secondary" />
                    ) : (
                        <ChevronUp className="w-4 h-4 text-nkz-text-secondary" />
                    )}
                >
                    {t('parcelModules.title')}
                </ListRow>
            </h4>

            {!collapsed && (
                <div className="px-4 pb-4">
                    <p className="mb-3 text-xs text-nkz-text-secondary">{t('parcelModules.hint')}</p>
                    {loading ? (
                        <div className="flex items-center gap-2 text-sm text-nkz-text-secondary">
                            <Spinner size="sm" />
                            <span>{t('parcelModules.loading')}</span>
                        </div>
                    ) : loadError ? (
                        <p className="text-sm text-nkz-danger-strong italic">{t('parcelModules.loadError')}</p>
                    ) : activatableModules.length === 0 ? (
                        <p className="text-sm text-nkz-muted italic">{t('parcelModules.noModules')}</p>
                    ) : (
                        <SettingsList>
                            {activatableModules.map((m) => {
                                const activation = activations[m.id];
                                const status = activation?.setup_status;
                                // Only show the switch as ON when setup actually
                                // succeeded — enabled=true with status='error' means
                                // the user asked to activate it but it didn't work;
                                // showing ON next to the error badge reads as broken.
                                const enabled = (activation?.enabled ?? false) && status !== 'error';
                                const isBusy = busy?.parcelId === parcelId && busy.moduleId === m.id;
                                const label = moduleLabel(m, language);

                                // The state is said once: the switch says on or off, and a
                                // badge only what the switch cannot (pending, failed). Who
                                // cannot change it reads the state as text, with no switch.
                                const badge = status && (status !== 'ok' || (!canManage && enabled)) ? (
                                    <Badge intent={STATUS_INTENT[status]}>{statusLabel(status)}</Badge>
                                ) : null;

                                return (
                                    <SettingsItem
                                        key={m.id}
                                        label={label}
                                        control={
                                            <div className="flex items-center gap-2">
                                                {badge && status === 'error' && activation?.last_error ? (
                                                    <Tooltip
                                                        content={t('parcelModules.lastError', { error: activation.last_error })}
                                                        side="top"
                                                    >
                                                        <span>{badge}</span>
                                                    </Tooltip>
                                                ) : (
                                                    badge
                                                )}
                                                {canManage && status === 'error' && (
                                                    <Button variant="ghost"
                                                        className="text-xs text-nkz-info hover:underline"
                                                        onClick={() => handleToggle(m.id, label, true)}
                                                        disabled={isBusy}
                                                    >
                                                        {t('retry')}
                                                    </Button>
                                                )}
                                                {isBusy ? (
                                                    <Spinner size="sm" />
                                                ) : !canManage ? (
                                                    !badge && <span className="text-sm text-nkz-text-secondary">{t('inactive')}</span>
                                                ) : (
                                                    <Switch
                                                        checked={enabled}
                                                        onChange={(next) => handleToggle(m.id, label, next)}
                                                        disabled={isBusy || !canManage}
                                                        label={enabled ? t('active') : t('inactive')}
                                                        labelPosition="left"
                                                    />
                                                )}
                                            </div>
                                        }
                                    />
                                );
                            })}
                        </SettingsList>
                    )}
                </div>
            )}
        </div>
    );
};
