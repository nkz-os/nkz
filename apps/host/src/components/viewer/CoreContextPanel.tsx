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
import { batteryPercent } from '@/utils/batteryLevel';
import { failureText } from '@/utils/requestFailure';
import { ParcelDetailsPanel } from '@/components/parcels/ParcelDetailsPanel';
import { TimelineView } from '@/components/Timeline/TimelineView';
import { useTelemetry } from '@/hooks/useTelemetry';
import { magnitudeName } from '@/utils/deviceMeasurement';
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
import { SensorReadings } from './SensorReadings';
import { openEntityEditor } from '@/components/EntityEditor/events';
import { DATE_TIME, formatDate, TIME_MINUTES, TIME_SECONDS } from '@/utils/dateLocale';
import { figureName, isComputedStation, latestTitle } from '@/utils/weatherNames';

interface CoreContextPanelProps {
    entityData?: any;
}

// =============================================================================
// Sensor Details Panel - Specialized view for a sensor (Device, AgriSensor)
// =============================================================================

const SensorDetailsPanel: React.FC<{ entityData: any; children?: React.ReactNode }> = ({ entityData, children }) => {
    const { t, language } = useI18n();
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
    const measured = controlledPropertyText(entityData);
    const sensorType = (measured && measured.split(', ').map((channel) => magnitudeName(t, channel)).join(', ')) ||
        (entityData['https://smartdatamodels.org/name']?.value ? t('viewer.sensor.iot_sensor') : t('viewer.sensor.generic_sensor'));

    const sensorName = entityData.name?.value ||
        entityData['https://smartdatamodels.org/name']?.value ||
        entityData.id?.split(':').pop();

    const location = entityData.location?.value || entityData.location;

    const sensorStatus = readEntityStatus(entityData);
    // A state the platform knows is named in the page language; any other is shown as it arrives.
    const stateName = (state: string) => { const key = `viewer.sensor.state.${state}`; const name = t(key); return name === key ? state : name; };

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
                    <h3 className="font-semibold text-nkz-text-primary truncate" title={sensorName}>
                        {sensorName}
                    </h3>
                    <p className="text-sm text-nkz-text-muted">{sensorType}</p>
                    {sensorStatus && (
                        <span className={`inline-flex items-center px-2.5 py-1 mt-1 rounded-full text-xs font-medium ${['active', 'online', 'working'].includes(sensorStatus)
                            ? 'bg-nkz-success-soft text-nkz-success-strong'
                            : sensorStatus === 'error' ? 'bg-nkz-danger-soft text-nkz-danger-strong' : 'bg-nkz-surface-sunken text-nkz-text-secondary'}`}>
                            {stateName(sensorStatus)}
                        </span>
                    )}
                </div>
            </div>

            {children}

            {/* Location */}
            {location && (
                <div className="bg-nkz-surface-sunken rounded-lg p-3 border border-nkz-border">
                    <div className="flex items-start gap-2">
                        <MapPin className="w-4 h-4 text-nkz-text-muted mt-0.5" />
                        <div className="flex-1 min-w-0">
                            <p className="text-xs font-semibold text-nkz-text-secondary mb-1">{t('viewer.sensor.location')}</p>
                            {location.type === 'Point' && location.coordinates ? (
                                <div className="text-xs font-mono text-nkz-text-secondary">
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
                                <p className="text-xs text-nkz-text-secondary truncate">{JSON.stringify(location)}</p>
                            )}
                        </div>
                    </div>
                </div>
            )}

            {/* Properties */}
            {attributes.length > 0 && (
                <div className="space-y-2">
                    <div className="flex items-center gap-2 text-sm font-medium text-nkz-text-secondary">
                        <Info className="w-4 h-4" />
                        {t('viewer.sensor.properties')}
                    </div>
                    <div className="space-y-2 border border-nkz-border rounded-lg p-3 bg-nkz-surface">
                        {attributes.map(attr => (
                            <div key={attr.key} className="flex flex-col border-b border-nkz-border last:border-0 pb-2 last:pb-0 mb-2 last:mb-0">
                                <span className="text-xs text-nkz-text-muted uppercase font-semibold">{attr.label}</span>
                                <div className="flex justify-between items-baseline">
                                    <span className="text-sm font-medium text-nkz-text-primary">
                                        {typeof attr.value === 'object' && attr.value !== null
                                            ? (attr.value.type === 'Point' && attr.value.coordinates
                                                ? `${attr.value.coordinates[1]?.toFixed(6)}, ${attr.value.coordinates[0]?.toFixed(6)}`
                                                : JSON.stringify(attr.value).substring(0, 60))
                                            : String(attr.value)} {attr.unit ? <span className="text-nkz-text-muted text-xs ml-1">{attr.unit}</span> : ''}
                                    </span>
                                    {attr.observedAt && (
                                        <span className="text-[10px] text-nkz-text-muted">
                                            {formatDate(attr.observedAt, language, TIME_MINUTES)}
                                        </span>
                                    )}
                                </div>
                            </div>
                        ))}
                    </div>
                </div>
            )}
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

        // `readings` is the station's latest values: the telemetry section below shows them, with their units.
        const systemFields = ['id', 'type', '@context', '@id', 'readings'];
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
                <div className="mt-4 p-3 rounded-lg bg-nkz-surface-sunken border border-dashed border-nkz-border">
                    <p className="text-xs text-nkz-text-muted text-center">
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
                        className="p-3 rounded-lg bg-nkz-surface-sunken border border-nkz-border"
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
                                <h4 className="font-medium text-sm text-nkz-text-primary mb-1">
                                    {module.displayName}
                                </h4>
                                {module.contextPanel.description && (
                                    <p className="text-xs text-nkz-text-secondary mb-1">
                                        {module.contextPanel.description}
                                    </p>
                                )}
                                {module.contextPanel.instructions && (
                                    <p className="text-xs text-nkz-text-muted italic">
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
                <div className="p-4 rounded-full bg-nkz-surface-sunken mb-4">
                    <MapPin className="w-8 h-8 text-nkz-text-muted" />
                </div>
                <h3 className="font-medium text-nkz-text-secondary mb-2">{t('viewer.context.no_entity')}</h3>
                <p className="text-sm text-nkz-text-muted">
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
            case 'Building': return <Building className="w-5 h-5 text-nkz-text-secondary" />;
            default: return <MapPin className="w-5 h-5 text-nkz-text-muted" />;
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
            <div className="px-4 py-3 border-b border-nkz-border bg-nkz-surface-sunken flex items-center justify-between">
                <h2 className="font-semibold text-nkz-text-primary flex items-center gap-2">
                    {getEntityIcon()}
                    {t('viewer.context.details')}
                </h2>
                <div className="flex items-center gap-1">
                {selectedEntityId && selectedEntityType && (
                    <Button variant="ghost"
                        onClick={() => openEntityEditor(selectedEntityId, selectedEntityType)}
                        className="p-1.5 rounded-lg hover:bg-nkz-surface-sunken text-nkz-text-muted"
                        title={t('viewer.context.edit')}
                    >
                        <Pencil className="w-4 h-4" />
                    </Button>
                )}
                <Button variant="ghost"
                    onClick={clearSelection}
                    className="p-1.5 rounded-lg hover:bg-nkz-surface-sunken text-nkz-text-muted"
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
                    <SensorDetailsPanel entityData={entityData}>
                        <TelemetryTabsSection
                            entityId={selectedEntityId}
                            entityType={selectedEntityType}
                            entityName={entityData?.name}
                            entityData={entityData}
                        />
                    </SensorDetailsPanel>
                ) : selectedEntityType === 'WeatherObserved' && entityData ? (
                    <div className="p-4 space-y-4">
                        {/* Entity Header for WeatherObserved */}
                        <div className="flex items-start gap-3">
                            <div className="p-2 rounded-lg bg-sky-50">
                                {getEntityIcon()}
                            </div>
                            <div className="flex-1 min-w-0">
                                <h3 className="font-semibold text-nkz-text-primary truncate">{getEntityName()}</h3>
                                <p className="text-sm text-nkz-text-muted">{selectedEntityType}</p>
                                <p className="text-xs text-nkz-text-muted font-mono truncate mt-1">{selectedEntityId}</p>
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
                                <h3 className="font-semibold text-nkz-text-primary truncate">{getEntityName()}</h3>
                                <p className="text-sm text-nkz-text-muted">{selectedEntityType}</p>
                                <p className="text-xs text-nkz-text-muted font-mono truncate mt-1">{selectedEntityId}</p>
                            </div>
                        </div>

                        {/* Status Badge */}
                        {status && (
                            <div className={`inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium ${status === 'active' || status === 'online' || status === 'working'
                                ? 'bg-nkz-success-soft text-nkz-success-strong'
                                : status === 'idle'
                                    ? 'bg-nkz-warning-soft text-nkz-warning-strong'
                                    : status === 'error'
                                        ? 'bg-nkz-danger-soft text-nkz-danger-strong'
                                        : 'bg-nkz-surface-sunken text-nkz-text-secondary'
                                }`}>
                                {status}
                            </div>
                        )}

                        {/* Entity Details Section */}
                        {entityData && getAllAttributes.length > 0 && (
                            <div className="space-y-3">
                                <div className="flex items-center gap-2 text-sm font-medium text-nkz-text-secondary">
                                    <Info className="w-4 h-4" />
                                    {t('viewer.context.properties')}
                                </div>
                                <div className="space-y-2 text-sm border border-nkz-border rounded-lg p-3 bg-nkz-surface-sunken">
                                    {getAllAttributes.slice(0, 10).map((attr) => (
                                        <div key={attr.key} className="flex justify-between items-start gap-2">
                                            <span className="text-nkz-text-secondary min-w-0 flex-1">{attr.label}</span>
                                            <div className="text-right min-w-0 flex-1">
                                                <span className="font-medium text-nkz-text-primary break-words">
                                                    {formatAttributeValue(attr.value)}
                                                </span>
                                                {attr.observedAt && (
                                                    <p className="text-xs text-nkz-text-muted mt-0.5">
                                                        {formatDate(attr.observedAt, language, DATE_TIME)}
                                                    </p>
                                                )}
                                            </div>
                                        </div>
                                    ))}
                                    {getAllAttributes.length > 10 && (
                                        <div className="text-xs text-nkz-text-muted text-center pt-2 border-t border-nkz-border">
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
                                // A station carries its latest readings itself: they are shown even when no telemetry answers for it.
                                entityData={selectedEntityType === 'WeatherStation' ? entityData : undefined}
                            />
                        )}

                        {/* History Section (Structure for future implementation) */}
                        <div className="space-y-2">
                            <div className="flex items-center gap-2 text-sm font-medium text-nkz-text-secondary">
                                <Clock className="w-4 h-4" />
                                {t('viewer.context.change_history')}
                            </div>
                            <div className="border border-nkz-border rounded-lg p-4 bg-nkz-surface-sunken">
                                <p className="text-xs text-nkz-text-muted text-center">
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
                <div className="px-4 py-3 border-t border-nkz-border bg-nkz-surface-sunken">
                    <Button variant="ghost"
                        onClick={clearSelection}
                        className="w-full py-2 text-sm text-nkz-text-secondary hover:text-nkz-text-primary hover:bg-nkz-surface-sunken rounded-lg transition-colors"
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

/** How often the real-time section asks again: machines and sensors, and weather stations. */
export const LIVE_POLL_MS = 5_000;
export const STATION_POLL_MS = 60_000;

const EntityTelemetrySection: React.FC<EntityTelemetrySectionProps> = ({
    entityId,
    entityType,
    entityName: _entityName,
    entityData,
}) => {
    const { t, language } = useI18n();
    // A weather station reports every few minutes at best: asking the broker once a minute is enough.
    const isStation = entityType === 'WeatherStation' || entityType === 'WeatherObserved';
    const computed = isComputedStation(entityId);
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
        pollingInterval: isStation ? STATION_POLL_MS : LIVE_POLL_MS,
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
        if (attr == null && entityData.readings && typeof entityData.readings === 'object') {
            attr = entityData.readings[key];
        }
        if (attr == null) return null;
        if (typeof attr === 'number') return attr;
        if (typeof attr === 'object' && attr !== null && 'value' in attr) {
            const v = (attr as any).value;
            if (typeof v === 'number') return v;
            if (typeof v === 'string') { const n = parseFloat(v); return isNaN(n) ? null : n; }
        }
        return null;
    };

    // Try telemetry API first, fall back to NGSI-LD entity data
    // A reading of 0 is a value: only a missing one falls through to the next source.
    const temperature = getMeasurementValue('temperature') ?? getMeasurementValue('airTemperature')
        ?? getEntityAttrValue('airTemperature') ?? getEntityAttrValue('temperature');
    const humidity = getMeasurementValue('humidity') ?? getMeasurementValue('relativeHumidity')
        ?? getEntityAttrValue('relativeHumidity') ?? getEntityAttrValue('humidity');
    const moisture = getMeasurementValue('moisture') ?? getMeasurementValue('soilMoisture')
        ?? getEntityAttrValue('soilMoisture') ?? getEntityAttrValue('moisture');
    const batteryMeasured = getMeasurementValue('batteryLevel');
    const battery = batteryMeasured !== null
        ? batteryPercent(batteryMeasured, getMeasurementUnit('batteryLevel'))
        : batteryPercent(getMeasurementValue('battery') ?? getEntityAttrValue('batteryLevel'));
    const pressure = getMeasurementValue('pressure') ?? getMeasurementValue('atmosphericPressure')
        ?? getEntityAttrValue('atmosphericPressure') ?? getEntityAttrValue('pressure');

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
    const displayTimestamp = latestTelemetry?.observed_at || entityObservedAt
        || (typeof entityData?.readings?.observedAt === 'string' ? entityData.readings.observedAt : null);

    return (
        <div className="space-y-2">
            <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-medium text-nkz-text-secondary">
                    <Activity className="w-4 h-4" />
                    {latestTitle(t, computed, 'viewer.telemetry.realtime')}
                </div>
                <div className="flex items-center gap-2">
                    <div className={`w-2 h-2 rounded-full ${isConnected || hasEntityData ? 'bg-nkz-success animate-pulse' : 'bg-gray-400'}`} />
                    {displayTimestamp && (
                        <span className="text-xs text-nkz-text-muted">
                            {formatDate(displayTimestamp, language, TIME_SECONDS)}
                        </span>
                    )}
                    <Button variant="ghost"
                        onClick={refreshLatest}
                        disabled={isLoadingLatest}
                        className="p-1 rounded hover:bg-nkz-surface-sunken text-nkz-text-muted hover:text-nkz-text-primary transition-colors"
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
                <div className="border border-nkz-border rounded-lg p-4 bg-nkz-surface-sunken">
                    <div className="flex items-center justify-center gap-2 text-sm text-nkz-text-muted">
                        <Loader2 className="w-4 h-4 animate-spin" />
                        {t('viewer.telemetry.loading')}
                    </div>
                </div>
            ) : telemetryError && !entityData ? (
                <div className="border border-nkz-danger/30 rounded-lg p-4 bg-nkz-danger-soft">
                    <div className="flex items-center gap-2 text-sm text-nkz-danger-strong">
                        <AlertCircle className="w-4 h-4" />
                        <span>{failureText(t, t('viewer.telemetry.load_error'), telemetryError)}</span>
                    </div>
                </div>
            ) : latestTelemetry || (temperature !== null || humidity !== null || moisture !== null || battery !== null || pressure !== null) ? (
                <div className="border border-nkz-border rounded-lg p-4 bg-nkz-surface-sunken">
                    <div className="grid grid-cols-2 gap-3">
                        {temperature !== null && (
                            <div className="bg-nkz-danger-soft p-2 rounded-lg border border-nkz-danger/30">
                                <div className="flex items-center justify-between mb-1">
                                    <Thermometer className="w-4 h-4 text-nkz-danger-strong" />
                                    <span className="text-xs text-nkz-text-secondary">{getMeasurementUnit('temperature') || '°C'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-danger-strong">{temperature.toFixed(1)}</div>
                                <div className="text-xs text-nkz-text-secondary mt-0.5">{figureName(t, 'temperature', computed)}</div>
                            </div>
                        )}

                        {humidity !== null && (
                            <div className="bg-nkz-info-soft p-2 rounded-lg border border-nkz-info/30">
                                <div className="flex items-center justify-between mb-1">
                                    <Droplets className="w-4 h-4 text-nkz-info-strong" />
                                    <span className="text-xs text-nkz-text-secondary">{getMeasurementUnit('humidity') || '%'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-info-strong">{humidity.toFixed(1)}</div>
                                <div className="text-xs text-nkz-text-secondary mt-0.5">{figureName(t, 'humidity', computed)}</div>
                            </div>
                        )}

                        {moisture !== null && (
                            <div className="bg-nkz-success-soft p-2 rounded-lg border border-nkz-success/30">
                                <div className="flex items-center justify-between mb-1">
                                    <Droplets className="w-4 h-4 text-nkz-success-strong" />
                                    <span className="text-xs text-nkz-text-secondary">{getMeasurementUnit('moisture') || '%'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-success-strong">{moisture.toFixed(1)}</div>
                                <div className="text-xs text-nkz-text-secondary mt-0.5">{t('viewer.telemetry.soil_moisture')}</div>
                            </div>
                        )}

                        {battery !== null && (
                            <div className="bg-nkz-success-soft p-2 rounded-lg border border-nkz-success/30">
                                <div className="flex items-center justify-between mb-1">
                                    <Zap className="w-4 h-4 text-nkz-success-strong" />
                                    <span className="text-xs text-nkz-text-secondary">%</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-success-strong">{battery}</div>
                                <div className="text-xs text-nkz-text-secondary mt-0.5">{t('sensors.battery')}</div>
                            </div>
                        )}

                        {pressure !== null && (
                            <div className="bg-nkz-info-soft p-2 rounded-lg border border-nkz-info/30">
                                <div className="flex items-center justify-between mb-1">
                                    <Gauge className="w-4 h-4 text-nkz-info-strong" />
                                    <span className="text-xs text-nkz-text-secondary">{getMeasurementUnit('pressure') || 'hPa'}</span>
                                </div>
                                <div className="text-lg font-bold text-nkz-info-strong">{pressure.toFixed(1)}</div>
                                <div className="text-xs text-nkz-text-secondary mt-0.5">{t('weather.pressure')}</div>
                            </div>
                        )}

                        {temperature === null && humidity === null && moisture === null &&
                            battery === null && pressure === null && (
                                <div className="col-span-2 text-center py-4 text-sm text-nkz-text-muted">
                                    {t('viewer.telemetry.no_data')}
                                </div>
                            )}
                    </div>

                    {latestTelemetry?.payload && Object.keys(latestTelemetry.payload).length > 0 && (
                        <details className="mt-3 pt-3 border-t border-nkz-border">
                            <summary className="cursor-pointer text-xs text-nkz-text-secondary hover:text-nkz-text-primary">
                                {t('viewer.telemetry.full_data')}
                            </summary>
                            <pre className="mt-2 p-2 bg-nkz-surface-sunken rounded text-xs overflow-auto max-h-32">
                                {JSON.stringify(latestTelemetry?.payload, null, 2)}
                            </pre>
                        </details>
                    )}
                </div>
            ) : (
                <div className="border border-nkz-border rounded-lg p-4 bg-nkz-surface-sunken">
                    <p className="text-xs text-nkz-text-muted text-center">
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

    if (entityType === 'Device') {
        return <SensorReadings key={entityId} deviceId={entityId} />;
    }

    return (
        <div className="space-y-2">
            {/* Tabs */}
            <div className="flex border-b border-nkz-border">
                <Button variant="ghost"
                    onClick={() => setActiveTab('realtime')}
                    className={`px-4 py-2 text-sm font-medium transition-colors ${activeTab === 'realtime'
                        ? 'border-b-2 border-nkz-info text-nkz-info'
                        : 'text-nkz-text-secondary hover:text-nkz-text-primary'
                        }`}
                >
                    {latestTitle(t, isComputedStation(entityId), 'viewer.telemetry.tab_realtime')}
                </Button>
                <Button variant="ghost"
                    onClick={() => setActiveTab('historical')}
                    className={`px-4 py-2 text-sm font-medium transition-colors ${activeTab === 'historical'
                        ? 'border-b-2 border-nkz-info text-nkz-info'
                        : 'text-nkz-text-secondary hover:text-nkz-text-primary'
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
