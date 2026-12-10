// =============================================================================
// Core Context Panel - Built-in widget for the right panel
// =============================================================================
// Displays details of the selected entity in the unified viewer.
// This is a "core" widget that's always available, not loaded from a module.

import React, { useMemo, useState } from 'react';
import { useViewer } from '@/context/ViewerContext';
import { useModules } from '@/context/ModuleContext';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { ParcelDetailsPanel } from '@/components/parcels/ParcelDetailsPanel';
import { TimelineView } from '@/components/Timeline/TimelineView';
import { useTelemetry } from '@/hooks/useTelemetry';
import { controlledPropertyText, readEntityStatus } from '@/types/assets';
import { Button } from '@nekazari/ui-kit';
import {

/* eslint-disable @typescript-eslint/no-explicit-any */
    MapPin,
    Bot,
    Gauge,
    Cloud,
    Tractor,
    Leaf,
    Building,
    X,
    Activity,
    Clock,
    Info,
    Thermometer,
    Droplets,
    Zap,
    Loader2,
    AlertCircle,
    Pencil,
} from 'lucide-react';
import { isGatewayDevice } from '@/utils/deviceIds';
import { openEntityEditor } from '@/components/EntityEditor/events';

interface CoreContextPanelProps {
    entityData?: any;
}

// =============================================================================
// Sensor Details Panel - Specialized view for a sensor (Device, AgriSensor)
// =============================================================================

const SensorDetailsPanel: React.FC<{ entityData: any }> = ({ entityData }) => {
    const { t } = useI18n();
    // Filter out technical/internal fields
    const ignoredFields = [
        'id', 'type', '@context', '@id',
        '_type', 'original_id', 'created_at', 'updated_at', 'service_path',
        'location', // Showed separately
        'placementState', 'icon2d', 'defaultIconKey',
        'status', 'deviceState', // Showed in header
    ];

    // Also ignore lengthy URLs keys if we found a cleaner alternative
    const isTechnicalKey = (key: string) => {
        if (key.startsWith('http')) {
            try {
                const host = new URL(key).hostname;
                if (host === 'smartdatamodels.org' || host.endsWith('.smartdatamodels.org')) {
                    return true;
                }
            } catch {
                // not a valid URL key
            }
        }
        return key.startsWith('urn:') || (key.length > 30 && !/^[A-Za-z0-9]+$/.test(key));
    };

    const attributes = useMemo(() => {
        if (!entityData) return [];

        return Object.entries(entityData)
            // Links to other entities are identifiers, not readings
            .filter(([key, value]: [string, any]) => !ignoredFields.includes(key) && !isTechnicalKey(key) && value?.type !== 'Relationship')
            .map(([key, value]: [string, any]) => ({
                key,
                label: key.replace(/([A-Z])/g, ' $1').replace(/^./, str => str.toUpperCase()).trim(),
                value: value?.value !== undefined ? value.value : value,
                unit: value?.unitCode || value?.unit,
                observedAt: value?.observedAt
            }));
    }, [entityData]);

    // Extract sensor specific info
    const sensorType = controlledPropertyText(entityData) ||
        (entityData['https://smartdatamodels.org/name']?.value ? t('viewer.sensor.iot_sensor') : t('viewer.sensor.generic_sensor'));

    const sensorName = entityData.name?.value ||
        entityData['https://smartdatamodels.org/name']?.value ||
        entityData.id?.split(':').pop();

    const location = entityData.location?.value || entityData.location;

    const sensorStatus = readEntityStatus(entityData);

    const formatCoordinate = (coord: any) => {
        if (typeof coord === 'number') return coord.toFixed(6);
        return coord;
    };

    return (
        <div className="p-4 space-y-4">
            {/* Header */}
            <div className="flex items-start gap-3">
                <div className="p-2 rounded-lg bg-orange-50 border border-orange-100">
                    <Gauge className="w-6 h-6 text-orange-600" />
                </div>
                <div className="flex-1 min-w-0">
                    <h3 className="font-semibold text-slate-800 truncate" title={sensorName}>
                        {sensorName}
                    </h3>
                    <p className="text-sm text-slate-500">{sensorType}</p>
                    <p className="text-xs text-slate-400 font-mono truncate mt-1">{entityData.id}</p>
                    {sensorStatus && (
                        <span className={`inline-flex items-center px-2.5 py-1 mt-1 rounded-full text-xs font-medium ${['active', 'online', 'working'].includes(sensorStatus)
                            ? 'bg-nkz-success-soft text-nkz-success-strong'
                            : sensorStatus === 'error' ? 'bg-nkz-danger-soft text-nkz-danger-strong' : 'bg-slate-100 text-slate-600'}`}>
                            {sensorStatus}
                        </span>
                    )}
                </div>
            </div>

            {/* Location */}
            {location && (
                <div className="bg-slate-50 rounded-lg p-3 border border-slate-200">
                    <div className="flex items-start gap-2">
                        <MapPin className="w-4 h-4 text-slate-500 mt-0.5" />
                        <div className="flex-1 min-w-0">
                            <p className="text-xs font-semibold text-slate-700 mb-1">{t('viewer.sensor.location')}</p>
                            {location.type === 'Point' && location.coordinates ? (
                                <div className="text-xs font-mono text-slate-600">
                                    <div className="flex justify-between">
                                        <span>Lat:</span>
                                        <span className="font-medium">{formatCoordinate(location.coordinates[1])}</span>
                                    </div>
                                    <div className="flex justify-between">
                                        <span>Lon:</span>
                                        <span className="font-medium">{formatCoordinate(location.coordinates[0])}</span>
                                    </div>
                                </div>
                            ) : (
                                <p className="text-xs text-slate-600 truncate">{JSON.stringify(location)}</p>
                            )}
                        </div>
                    </div>
                </div>
            )}

            {/* Properties */}
            {attributes.length > 0 && (
                <div className="space-y-2">
                    <div className="flex items-center gap-2 text-sm font-medium text-slate-700">
                        <Info className="w-4 h-4" />
                        {t('viewer.sensor.properties')}
                    </div>
                    <div className="space-y-2 border border-slate-200 rounded-lg p-3 bg-white">
                        {attributes.map(attr => (
                            <div key={attr.key} className="flex flex-col border-b border-slate-100 last:border-0 pb-2 last:pb-0 mb-2 last:mb-0">
                                <span className="text-xs text-slate-500 uppercase font-semibold">{attr.label}</span>
                                <div className="flex justify-between items-baseline">
                                    <span className="text-sm font-medium text-slate-800">
                                        {typeof attr.value === 'object' && attr.value !== null
                                            ? (attr.value.type === 'Point' && attr.value.coordinates
                                                ? `${attr.value.coordinates[1]?.toFixed(6)}, ${attr.value.coordinates[0]?.toFixed(6)}`
                                                : JSON.stringify(attr.value).substring(0, 60))
                                            : String(attr.value)} {attr.unit ? <span className="text-slate-500 text-xs ml-1">{attr.unit}</span> : ''}
                                    </span>
                                    {attr.observedAt && (
                                        <span className="text-[10px] text-slate-400">
                                            {new Date(attr.observedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                                        </span>
                                    )}
                                </div>
                            </div>
                        ))}
                    </div>
                </div>
            )}

            {/* Telemetry Section handled by parent */}
        </div>
    );
};

const CoreContextPanel: React.FC<CoreContextPanelProps> = ({ entityData }) => {
    const { t, language } = useI18n();
    const {
        selectedEntityId,
        selectedEntityType,
        clearSelection,
    } = useViewer();
    const { modules } = useModules();

    // All hooks must run before any early return (rules of hooks)
    const getAllAttributes = useMemo(() => {
        if (!entityData) return [];

        const systemFields = ['id', 'type', '@context', '@id'];
        const attributes: Array<{ key: string; value: any; label: string; observedAt?: string }> = [];

        Object.keys(entityData).forEach(key => {
            if (systemFields.includes(key)) return;

            const attr = entityData[key];
            const value = attr?.value !== undefined ? attr.value : attr;
            const observedAt = attr?.observedAt;

            if (value === null || value === undefined) return;

            const label = key
                .replace(/([A-Z])/g, ' $1')
                .replace(/^./, str => str.toUpperCase())
                .trim();

            attributes.push({ key, value, label, observedAt });
        });

        return attributes.sort((a, b) => a.label.localeCompare(b.label));
    }, [entityData]);

    const moduleContextPanelContent = useMemo(() => {
        const relevantModules = modules
            .filter(module => {
                const contextPanel = module.metadata?.contextPanel;
                if (!contextPanel) return false;
                if (module.tenantConfig?.enabled === false) return false;
                const relevantEntityTypes = contextPanel.entityTypes || [];
                if (relevantEntityTypes.length > 0 && selectedEntityType) {
                    return relevantEntityTypes.includes(selectedEntityType);
                }
                return true;
            })
            .map(module => ({
                id: module.id,
                displayName: moduleLabel(module, language),
                contextPanel: module.metadata?.contextPanel || {},
                icon: module.metadata?.icon || module.icon,
                color: module.metadata?.color || '#10B981',
            }));

        if (relevantModules.length === 0) {
            return (
                <div className="mt-4 p-3 rounded-lg bg-slate-50 border border-dashed border-slate-200">
                    <p className="text-xs text-slate-500 text-center">
                        {t('viewer.context.active_modules')}
                    </p>
                </div>
            );
        }

        return (
            <div className="mt-4 space-y-2">
                {relevantModules.map(module => (
                    <div
                        key={module.id}
                        className="p-3 rounded-lg bg-slate-50 border border-slate-200"
                        style={{
                            borderLeftColor: module.color,
                            borderLeftWidth: '3px',
                        }}
                    >
                        <div className="flex items-start gap-2">
                            {module.icon && (
                                <div
                                    className="p-1.5 rounded-md flex-shrink-0"
                                    style={{ backgroundColor: `${module.color}15` }}
                                >
                                    <Leaf className="w-4 h-4" style={{ color: module.color }} />
                                </div>
                            )}
                            <div className="flex-1 min-w-0">
                                <h4 className="font-medium text-sm text-slate-800 mb-1">
                                    {module.displayName}
                                </h4>
                                {module.contextPanel.description && (
                                    <p className="text-xs text-slate-600 mb-1">
                                        {module.contextPanel.description}
                                    </p>
                                )}
                                {module.contextPanel.instructions && (
                                    <p className="text-xs text-slate-500 italic">
                                        {module.contextPanel.instructions}
                                    </p>
                                )}
                            </div>
                        </div>
                    </div>
                ))}
            </div>
        );
    }, [modules, selectedEntityType, language]);

    // If no entity selected, show placeholder
    if (!selectedEntityId) {
        return (
            <div className="flex flex-col items-center justify-center h-full text-center px-4 py-8">
                <div className="p-4 rounded-full bg-slate-100 mb-4">
                    <MapPin className="w-8 h-8 text-slate-400" />
                </div>
                <h3 className="font-medium text-slate-700 mb-2">{t('viewer.context.no_entity')}</h3>
                <p className="text-sm text-slate-500">
                    {t('viewer.context.select_entity')}
                </p>
            </div>
        );
    }

    // Get icon based on entity type
    const getEntityIcon = () => {
        switch (selectedEntityType) {
            case 'AgriParcel': return <MapPin className="w-5 h-5 text-nkz-success" />;
            case 'AutonomousMobileRobot': return <Bot className="w-5 h-5 text-nkz-info" />;
            case 'Device':
            case 'AgriDevice':
            case 'AgriSensor': return <Gauge className="w-5 h-5 text-orange-600" />;
            case 'ManufacturingMachine': return <Tractor className="w-5 h-5 text-amber-600" />;
            case 'WeatherObserved': return <Cloud className="w-5 h-5 text-sky-600" />;
            case 'LivestockAnimal':
            case 'Animal': return <Leaf className="w-5 h-5 text-emerald-600" />;
            case 'AgriBuilding':
            case 'Building': return <Building className="w-5 h-5 text-slate-600" />;
            default: return <MapPin className="w-5 h-5 text-slate-500" />;
        }
    };

    // Get entity name from data
    const getEntityName = () => {
        if (!entityData) return selectedEntityId;
        return entityData.name?.value || entityData.name || entityData.cadastralReference || selectedEntityId;
    };

    // Get entity status
    const getEntityStatus = () => {
        if (!entityData) return null;
        return readEntityStatus(entityData);
    };

    // Format attribute value for display
    const formatAttributeValue = (value: any): string => {
        if (value === null || value === undefined) return '-';
        if (typeof value === 'boolean') return value ? t('viewer.context.yes') : t('viewer.context.no');
        if (typeof value === 'number') {
            // Format coordinates with more precision
            if (Math.abs(value) < 1 && Math.abs(value) > 0.0001) {
                return value.toFixed(6);
            }
            return value.toString();
        }
        if (Array.isArray(value)) {
            return value.length > 0 ? t('viewer.context.elements_count', { count: value.length }) : t('viewer.context.empty_list');
        }
        if (typeof value === 'object') {
            // Handle GeoJSON coordinates
            if (value.type === 'Point' && value.coordinates) {
                const [lon, lat] = value.coordinates;
                return `${lat.toFixed(6)}, ${lon.toFixed(6)}`;
            }
            if (value.type === 'Polygon' && value.coordinates) {
                return t('viewer.context.polygon_points', { count: value.coordinates[0]?.length || 0 });
            }
            return JSON.stringify(value).substring(0, 50) + '...';
        }
        return String(value);
    };

    const status = getEntityStatus();

    const isSensor = ['Device', 'AgriSensor', 'AgriDevice'].includes(selectedEntityType ?? '') && !isGatewayDevice(entityData);

    return (
        <div className="flex flex-col h-full">
            {/* Header */}
            <div className="px-4 py-3 border-b border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 flex items-center justify-between">
                <h2 className="font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-2">
                    {getEntityIcon()}
                    {t('viewer.context.details')}
                </h2>
                <div className="flex items-center gap-1">
                {selectedEntityId && selectedEntityType && (
                    <Button variant="ghost"
                        onClick={() => openEntityEditor(selectedEntityId, selectedEntityType)}
                        className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-400"
                        title={t('viewer.context.edit')}
                    >
                        <Pencil className="w-4 h-4" />
                    </Button>
                )}
                <Button variant="ghost"
                    onClick={clearSelection}
                    className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-400"
                    title={t('close')}
                >
                    <X className="w-4 h-4" />
                </Button>
                </div>
            </div>

            {/* Content */}
            <div className="flex-1 overflow-y-auto">
                {/* Special handling for Parcels - show ParcelDetailsPanel */}
                {selectedEntityType === 'AgriParcel' && entityData ? (
                    <ParcelDetailsPanel
                        parcel={entityData}
                        onClose={clearSelection}
                    />
                ) : isSensor && entityData ? (
                    <div className="">
                        <SensorDetailsPanel entityData={entityData} />

                        {/* Telemetry Section appended for Sensors */}
                        <div className="px-4 pb-4">
                            <TelemetryTabsSection
                                entityId={selectedEntityId}
                                entityType={selectedEntityType}
                                entityName={entityData?.name}
                                entityData={entityData}
                            />
                        </div>
                    </div>
                ) : selectedEntityType === 'WeatherObserved' && entityData ? (
                    <div className="p-4 space-y-4">
                        {/* Entity Header for WeatherObserved */}
                        <div className="flex items-start gap-3">
                            <div className="p-2 rounded-lg bg-sky-50">
                                {getEntityIcon()}
                            </div>
                            <div className="flex-1 min-w-0">
                                <h3 className="font-semibold text-slate-800 truncate">{getEntityName()}</h3>
                                <p className="text-sm text-slate-500">{selectedEntityType}</p>
                                <p className="text-xs text-slate-400 font-mono truncate mt-1">{selectedEntityId}</p>
                            </div>
                        </div>
                        {/* Telemetry Section for Virtual Weather Station */}
                        <TelemetryTabsSection
                            entityId={selectedEntityId}
                            entityType={selectedEntityType}
                            entityName={entityData?.name}
                            entityData={entityData}
                        />
                    </div>
                ) : (
                    <div className="p-4 space-y-4">
                        {/* Entity Header */}
                        <div className="flex items-start gap-3">
                            <div className="p-2 rounded-lg bg-nkz-info-soft">
                                {getEntityIcon()}
                            </div>
                            <div className="flex-1 min-w-0">
                                <h3 className="font-semibold text-slate-800 truncate">{getEntityName()}</h3>
                                <p className="text-sm text-slate-500">{selectedEntityType}</p>
                                <p className="text-xs text-slate-400 font-mono truncate mt-1">{selectedEntityId}</p>
                            </div>
                        </div>

                        {/* Status Badge */}
                        {status && (
                            <div className={`inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium ${status === 'active' || status === 'online' || status === 'working'
                                ? 'bg-nkz-success-soft text-nkz-success-strong'
                                : status === 'idle'
                                    ? 'bg-amber-100 text-amber-700'
                                    : status === 'error'
                                        ? 'bg-nkz-danger-soft text-nkz-danger-strong'
                                        : 'bg-slate-100 text-slate-600'
                                }`}>
                                {status}
                            </div>
                        )}

                        {/* Entity Details Section */}
                        {entityData && getAllAttributes.length > 0 && (
                            <div className="space-y-3">
                                <div className="flex items-center gap-2 text-sm font-medium text-slate-700">
                                    <Info className="w-4 h-4" />
                                    {t('viewer.context.properties')}
                                </div>
                                <div className="space-y-2 text-sm border border-slate-200 dark:border-slate-700 rounded-lg p-3 bg-slate-50 dark:bg-slate-800">
                                    {getAllAttributes.slice(0, 10).map((attr) => (
                                        <div key={attr.key} className="flex justify-between items-start gap-2">
                                            <span className="text-slate-600 min-w-0 flex-1">{attr.label}</span>
                                            <div className="text-right min-w-0 flex-1">
                                                <span className="font-medium text-slate-800 break-words">
                                                    {formatAttributeValue(attr.value)}
                                                </span>
                                                {attr.observedAt && (
                                                    <p className="text-xs text-slate-400 mt-0.5">
                                                        {new Date(attr.observedAt).toLocaleString('es-ES')}
                                                    </p>
                                                )}
                                            </div>
                                        </div>
                                    ))}
                                    {getAllAttributes.length > 10 && (
                                        <div className="text-xs text-slate-500 text-center pt-2 border-t border-slate-200">
                                            {t('viewer.context.more_properties', { count: getAllAttributes.length - 10 })}
                                        </div>
                                    )}
                                </div>
                            </div>
                        )}

                        {/* Telemetry Section with Tabs */}
                        {selectedEntityType && ['AutonomousMobileRobot', 'ManufacturingMachine', 'Device', 'WeatherStation'].includes(selectedEntityType) && (
                            <TelemetryTabsSection
                                entityId={selectedEntityId}
                                entityType={selectedEntityType}
                                entityName={entityData?.name}
                            />
                        )}

                        {/* History Section (Structure for future implementation) */}
                        <div className="space-y-2">
                            <div className="flex items-center gap-2 text-sm font-medium text-slate-700">
                                <Clock className="w-4 h-4" />
                                {t('viewer.context.change_history')}
                            </div>
                            <div className="border border-slate-200 dark:border-slate-700 rounded-lg p-4 bg-slate-50 dark:bg-slate-800">
                                <p className="text-xs text-slate-500 text-center">
                                    {t('viewer.context.change_history_unavailable')}
                                </p>
                                {/* TODO: Implement change history from audit logs */}
                            </div>
                        </div>

                        {/* Module-specific information from metadata */}
                        {moduleContextPanelContent}
                    </div>
                )}
            </div>

            {/* Actions - Only show for non-parcel entities */}
            {selectedEntityType !== 'AgriParcel' && (
                <div className="px-4 py-3 border-t border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800">
                    <Button variant="ghost"
                        onClick={clearSelection}
                        className="w-full py-2 text-sm text-slate-600 hover:text-slate-800 hover:bg-slate-100 rounded-lg transition-colors"
                    >
                        {t('viewer.context.clear_selection')}
                    </Button>
                </div>
            )}
        </div>
    );
};

// =============================================================================
// Entity Telemetry Section Component
// =============================================================================

interface EntityTelemetrySectionProps {
    entityId: string | null;
    entityType: string | null;
    entityName?: any;
    entityData?: any;
}

const EntityTelemetrySection: React.FC<EntityTelemetrySectionProps> = ({
    entityId,
    entityType: _entityType,
    entityName: _entityName,
    entityData,
}) => {
    const { t } = useI18n();
    const {
        latestTelemetry,
        isLoadingLatest,
        error: telemetryError,
        isConnected,
        getMeasurementValue,
        getMeasurementUnit,
        refreshLatest,
    } = useTelemetry({
        deviceId: entityId || '',
        autoFetch: !!entityId,
        enablePolling: !!entityId,
        pollingInterval: 5000,
        maxDataPoints: 20,
    });

    if (!entityId) {
        return null;
    }

    // Helper to extract numeric value from an entity attribute, checking both
    // top-level keys and the nested `readings` object used by getWeatherStations().
    const getEntityAttrValue = (key: string): number | null => {
        if (!entityData) return null;
        // Check top-level first
        let attr = entityData[key];
        // Fallback: getWeatherStations() nests telemetry under "readings"
        if (!attr && entityData.readings && typeof entityData.readings === 'object') {
            attr = entityData.readings[key];
        }
        if (!attr) return null;
        if (typeof attr === 'number') return attr;
        if (typeof attr === 'object' && attr !== null && 'value' in attr) {
            const v = (attr as any).value;
            if (typeof v === 'number') return v;
            if (typeof v === 'string') { const n = parseFloat(v); return isNaN(n) ? null : n; }
        }
        return null;
    };

    // Try telemetry API first, fall back to NGSI-LD entity data
    const temperature = getMeasurementValue('temperature') || getMeasurementValue('airTemperature')
        || getEntityAttrValue('airTemperature') || getEntityAttrValue('temperature');
    const humidity = getMeasurementValue('humidity') || getMeasurementValue('relativeHumidity')
        || getEntityAttrValue('relativeHumidity') || getEntityAttrValue('humidity');
    const moisture = getMeasurementValue('moisture') || getMeasurementValue('soilMoisture')
        || getEntityAttrValue('soilMoisture') || getEntityAttrValue('moisture');
    const battery = getMeasurementValue('batteryLevel') || getMeasurementValue('battery')
        || getEntityAttrValue('batteryLevel');
    const pressure = getMeasurementValue('pressure') || getMeasurementValue('atmosphericPressure')
        || getEntityAttrValue('atmosphericPressure') || getEntityAttrValue('pressure');

    // Extract most recent observedAt from NGSI-LD entity attributes
    const entityObservedAt = (() => {
        if (!entityData) return null;
        let latest: string | null = null;
        for (const val of Object.values(entityData)) {
            if (val && typeof val === 'object' && 'observedAt' in (val as any) && (val as any).observedAt) {
                const ts = (val as any).observedAt;
                if (!latest || ts > latest) latest = ts;
            }
        }
        return latest;
    })();

    const hasEntityData = temperature !== null || humidity !== null || moisture !== null || battery !== null || pressure !== null;
    const displayTimestamp = latestTelemetry?.observed_at || entityObservedAt;

    return (
        <div className="space-y-2">
            <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-medium text-slate-700">
                    <Activity className="w-4 h-4" />
                    {t('viewer.telemetry.realtime')}
                </div>
                <div className="flex items-center gap-2">
                    <div className={`w-2 h-2 rounded-full ${isConnected || hasEntityData ? 'bg-nkz-success animate-pulse' : 'bg-gray-400'}`} />
                    {displayTimestamp && (
                        <span className="text-xs text-slate-500">
                            {new Date(displayTimestamp).toLocaleTimeString('es-ES', {
                                hour: '2-digit',
                                minute: '2-digit',
                                second: '2-digit'
                            })}
                        </span>
                    )}
                    <Button variant="ghost"
                        onClick={refreshLatest}
                        disabled={isLoadingLatest}
                        className="p-1 rounded hover:bg-slate-100 text-slate-500 hover:text-slate-700 transition-colors"
                        title={t("refresh")}
                    >
                        {isLoadingLatest ? (
                            <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                            <Activity className="w-3 h-3" />
                        )}
                    </Button>
                </div>
            </div>

            {isLoadingLatest && !latestTelemetry && !entityData ? (
                <div className="border border-slate-200 dark:border-slate-700 rounded-lg p-4 bg-slate-50 dark:bg-slate-800">
                    <div className="flex items-center justify-center gap-2 text-sm text-slate-500">
                        <Loader2 className="w-4 h-4 animate-spin" />
                        {t('viewer.telemetry.loading')}
                    </div>
                </div>
            ) : telemetryError && !entityData ? (
                <div className="border border-red-200 rounded-lg p-4 bg-nkz-danger-soft dark:bg-red-950/30">
                    <div className="flex items-center gap-2 text-sm text-nkz-danger-strong">
                        <AlertCircle className="w-4 h-4" />
                        <span>{telemetryError}</span>
                    </div>
                </div>
            ) : latestTelemetry || (temperature !== null || humidity !== null || moisture !== null || battery !== null || pressure !== null) ? (
                <div className="border border-slate-200 dark:border-slate-700 rounded-lg p-4 bg-slate-50 dark:bg-slate-800">
                    <div className="grid grid-cols-2 gap-3">
                        {temperature !== null && (
                            <div className="bg-gradient-to-br from-red-50 to-orange-50 p-2 rounded-lg border border-red-100">
                                <div className="flex items-center justify-between mb-1">
                                    <Thermometer className="w-4 h-4 text-nkz-danger-strong" />
                                    <span className="text-xs text-slate-600">{getMeasurementUnit('temperature') || '°C'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-danger-strong">{temperature.toFixed(1)}</div>
                                <div className="text-xs text-slate-600 mt-0.5">{t('weather.temperature')}</div>
                            </div>
                        )}

                        {humidity !== null && (
                            <div className="bg-gradient-to-br from-blue-50 to-cyan-50 p-2 rounded-lg border border-blue-100">
                                <div className="flex items-center justify-between mb-1">
                                    <Droplets className="w-4 h-4 text-nkz-info" />
                                    <span className="text-xs text-slate-600">{getMeasurementUnit('humidity') || '%'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-info">{humidity.toFixed(1)}</div>
                                <div className="text-xs text-slate-600 mt-0.5">{t('weather.humidity')}</div>
                            </div>
                        )}

                        {moisture !== null && (
                            <div className="bg-gradient-to-br from-green-50 to-emerald-50 p-2 rounded-lg border border-green-100">
                                <div className="flex items-center justify-between mb-1">
                                    <Droplets className="w-4 h-4 text-nkz-success" />
                                    <span className="text-xs text-slate-600">{getMeasurementUnit('moisture') || '%'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-success-strong">{moisture.toFixed(1)}</div>
                                <div className="text-xs text-slate-600 mt-0.5">{t('viewer.telemetry.soil_moisture')}</div>
                            </div>
                        )}

                        {battery !== null && (
                            <div className="bg-gradient-to-br from-emerald-50 to-teal-50 p-2 rounded-lg border border-emerald-100">
                                <div className="flex items-center justify-between mb-1">
                                    <Zap className="w-4 h-4 text-emerald-600" />
                                    <span className="text-xs text-slate-600">{getMeasurementUnit('batteryLevel') || '%'}</span>
                                </div>
                                <div className="text-lg font-bold text-emerald-700">{battery.toFixed(1)}</div>
                                <div className="text-xs text-slate-600 mt-0.5">{t('sensors.battery')}</div>
                            </div>
                        )}

                        {pressure !== null && (
                            <div className="bg-gradient-to-br from-purple-50 to-indigo-50 p-2 rounded-lg border border-purple-100">
                                <div className="flex items-center justify-between mb-1">
                                    <Gauge className="w-4 h-4 text-purple-600" />
                                    <span className="text-xs text-slate-600">{getMeasurementUnit('pressure') || 'hPa'}</span>
                                </div>
                                <div className="text-lg font-bold text-purple-700">{pressure.toFixed(1)}</div>
                                <div className="text-xs text-slate-600 mt-0.5">{t('weather.pressure')}</div>
                            </div>
                        )}

                        {temperature === null && humidity === null && moisture === null &&
                            battery === null && pressure === null && (
                                <div className="col-span-2 text-center py-4 text-sm text-slate-500">
                                    {t('viewer.telemetry.no_data')}
                                </div>
                            )}
                    </div>

                    {latestTelemetry?.payload && Object.keys(latestTelemetry.payload).length > 0 && (
                        <details className="mt-3 pt-3 border-t border-slate-200">
                            <summary className="cursor-pointer text-xs text-slate-600 hover:text-slate-900">
                                {t('viewer.telemetry.full_data')}
                            </summary>
                            <pre className="mt-2 p-2 bg-slate-100 rounded text-xs overflow-auto max-h-32">
                                {JSON.stringify(latestTelemetry?.payload, null, 2)}
                            </pre>
                        </details>
                    )}
                </div>
            ) : (
                <div className="border border-slate-200 dark:border-slate-700 rounded-lg p-4 bg-slate-50 dark:bg-slate-800">
                    <p className="text-xs text-slate-500 text-center">
                        {t('viewer.telemetry.no_data')}
                    </p>
                </div>
            )}
        </div>
    );
};

// =============================================================================
// Telemetry Tabs Section Component (Tiempo Real | Histórico)
// =============================================================================

interface TelemetryTabsSectionProps {
    entityId: string | null;
    entityType: string | null;
    entityName?: any;
    entityData?: any;
}

const TelemetryTabsSection: React.FC<TelemetryTabsSectionProps> = ({
    entityId,
    entityType,
    entityName,
    entityData,
}) => {
    const { t } = useI18n();
    const [activeTab, setActiveTab] = useState<'realtime' | 'historical'>('realtime');

    if (!entityId) {
        return null;
    }

    return (
        <div className="space-y-2">
            {/* Tabs */}
            <div className="flex border-b border-slate-200">
                <Button variant="ghost"
                    onClick={() => setActiveTab('realtime')}
                    className={`px-4 py-2 text-sm font-medium transition-colors ${activeTab === 'realtime'
                        ? 'border-b-2 border-blue-600 text-nkz-info'
                        : 'text-slate-600 hover:text-slate-900'
                        }`}
                >
                    {t('viewer.telemetry.tab_realtime')}
                </Button>
                <Button variant="ghost"
                    onClick={() => setActiveTab('historical')}
                    className={`px-4 py-2 text-sm font-medium transition-colors ${activeTab === 'historical'
                        ? 'border-b-2 border-blue-600 text-nkz-info'
                        : 'text-slate-600 hover:text-slate-900'
                        }`}
                >
                    {t('viewer.telemetry.tab_historical')}
                </Button>
            </div>

            {/* Tab Content */}
            <div className="mt-2">
                {activeTab === 'realtime' ? (
                    <EntityTelemetrySection
                        entityId={entityId}
                        entityType={entityType}
                        entityName={entityName}
                        entityData={entityData}
                    />
                ) : (
                    <TimelineView
                        entityId={entityId}
                        entityType={entityType || undefined}
                        entityName={typeof entityName === 'object' && entityName?.value
                            ? entityName.value
                            : typeof entityName === 'string'
                                ? entityName
                                : entityId.split(':').pop() || 'Entidad'}
                    />
                )}
            </div>
        </div>
    );
};

export default CoreContextPanel;
