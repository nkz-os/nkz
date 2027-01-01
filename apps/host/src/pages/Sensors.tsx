// =============================================================================
// Sensors Management Page - Health Data Grid (Orion-Native)
// =============================================================================

import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useI18n } from '@/context/I18nContext';
import { useAuth } from '@/context/KeycloakAuthContext';
import api from '@/services/api';
import { EntityWizard } from '@/components/EntityWizard';
import { DeleteConfirmationModal } from '@/components/AssetManager/DeleteConfirmationModal';
import { useEntityDependencies } from '@/hooks/useEntityDependencies';
import { useToastContext } from '@/context/ToastContext';
import { logger } from '@/utils/logger';
import { UnifiedAsset } from '@/types/assets';
import { formatReading } from '@/utils/formatReading';
import {
/* eslint-disable @typescript-eslint/no-explicit-any */
  Gauge,
  Plus,
  Search,
  RefreshCw,
  Activity,
  Battery,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Trash2,
  MapPin,
  Wifi,
  WifiOff,
  AlertTriangle,
  HelpCircle,
  Thermometer,
} from 'lucide-react';
import { formatDistanceToNow, parseISO } from 'date-fns';
import { es, enUS, eu } from 'date-fns/locale';
import { Button, Input } from '@nekazari/ui-kit';
import { batteryPercent } from '@/utils/batteryLevel';
import { parcelApi } from '@/services/parcelApi';
import { DATALOGGER_INSTALLER_ROLES, listDataloggers } from '@/services/dataloggersApi';
import {
  NO_LOGGER, buildRows, filterRows, nextSort, sortRows, toLoggerSummary,
  type LoggerSummary, type SensorSort, type SortKey,
} from './sensors/sensorList';
import { SortHeader } from './sensors/SortHeader';
import { LoggerStrip } from './sensors/LoggerStrip';
import { failureMessage } from '@/utils/requestFailure';

interface SensorEntity {
  id: string;
  type: string;
  name?: { value: string };
  description?: { value: string };
  batteryLevel?: { value: number; unitCode?: string; observedAt?: string };
  location?: { value: any };
  observedAt?: string;
  // Dynamic attributes
  [key: string]: any;
}

/** Structural and registration attributes that are not measurements. */
export const SKIP_KEYS = new Set([
  'id', 'type', '@context', 'name', 'description', 'location', 'batteryLevel',
  'observedAt', 'dateCreated', 'dateModified', 'refDeviceModel', 'refDeviceProfile',
  'owner', 'source', 'dataProvider', 'seeAlso', 'controlledProperty',
  'deviceState', 'dateInstalled', 'deviceCategory', 'category',
  'profileCode', 'sensorType', 'externalId', 'installedAt',
]);

export const Sensors: React.FC = () => {
  const navigate = useNavigate();
  const { t, language } = useI18n();
  const { hasAnyRole } = useAuth();

  // Auth state
  const canEdit = hasAnyRole(['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant']);

  // Data state
  const [sensors, setSensors] = useState<SensorEntity[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  // Read next to the sensors, each on its own: null means that read did not answer, never "there are none".
  const [loggers, setLoggers] = useState<LoggerSummary[] | null>([]);
  const [parcelNames, setParcelNames] = useState<Map<string, string>>(new Map());
  const canManageLoggers = hasAnyRole(DATALOGGER_INSTALLER_ROLES);

  // Order and datalogger filter of the table. Installers think by datalogger first.
  const [sort, setSort] = useState<SensorSort>({ key: 'logger', direction: 'asc' });
  const [loggerFilter, setLoggerFilter] = useState<string | null>(null);

  // Pagination state (the whole list is loaded, so the search covers every sensor)
  const [page, setPage] = useState(0);
  const pageSize = 25;

  // Wizard state
  const [showWizard, setShowWizard] = useState(false);

  // Search state
  const [searchTerm, setSearchTerm] = useState('');
  
  // Delete modal state
  const [deleteModal, setDeleteModal] = useState<{
    entities: UnifiedAsset[];
    dependencies: any[];
    isBlocked: boolean;
  } | null>(null);
  
  // Hooks
  const { success: toastSuccess, error: toastError } = useToastContext();
  const { checkDependenciesBatch, shouldBlockDeletion, isChecking: isCheckingDependencies } = useEntityDependencies();

  const loadLoggers = useCallback(async () => {
    try {
      setLoggers((await listDataloggers()).map(toLoggerSummary));
    } catch (error) {
      logger.error('Error loading dataloggers:', error);
      setLoggers(null);
    }
  }, []);

  const loadParcelNames = useCallback(async () => {
    try {
      setParcelNames(await parcelApi.listParcelNames());
    } catch (error) {
      // Names already read stay; a parcel without a name shows a dash, never its identifier.
      logger.error('Error loading parcel names:', error);
    }
  }, []);

  const loadSensors = useCallback(async () => {
    setLoading(true);
    try {
      setSensors(await api.listSensors() as unknown as SensorEntity[]);
      setLoadError(false);
    } catch (error) {
      // What was already read stays on screen: a failed read is not an empty list.
      logger.error('Error loading sensors:', error);
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  // Dataloggers and parcel names are read once when the page opens and again only when the person
  // asks for a refresh: never on a deletion, a filter or a sort.
  const loadAll = useCallback(() => {
    void loadLoggers();
    void loadParcelNames();
    return loadSensors();
  }, [loadLoggers, loadParcelNames, loadSensors]);

  // Initial load
  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const rows = React.useMemo(() => buildRows(sensors, loggers ?? [], parcelNames), [sensors, loggers, parcelNames]);
  const found = React.useMemo(
    () => sortRows(filterRows(rows, searchTerm, loggerFilter), sort),
    [rows, searchTerm, loggerFilter, sort],
  );
  const sensorCountOf = (loggerId: string) =>
    rows.filter((row) => (loggerId === NO_LOGGER ? row.logger === null : row.logger?.id === loggerId)).length;
  const sortBy = (column: SortKey) => { setSort((current) => nextSort(current, column)); setPage(0); };
  // A deletion may leave the page beyond the last one.
  const currentPage = Math.min(page, Math.max(0, Math.ceil(found.length / pageSize) - 1));
  const shown = found.slice(currentPage * pageSize, (currentPage + 1) * pageSize);

  // Helper to get locale for dates
  const getDateLocale = () => {
    switch (language) {
      case 'eu': return eu;
      case 'es': return es;
      default: return enUS;
    }
  };

  const formatDay = (iso: string) => parseISO(iso).toLocaleDateString(language);

  // Status calculation
  const getStatus = (sensor: SensorEntity) => {
    // NGSI-LD has observedAt per-attribute, NOT at entity root level.
    // Iterate all attributes to find the most recent observedAt.
    let lastActivityStr: string | undefined;

    for (const val of Object.values(sensor)) {
      if (val && typeof val === 'object' && 'observedAt' in val && val.observedAt) {
        if (!lastActivityStr || val.observedAt > lastActivityStr) {
          lastActivityStr = val.observedAt;
        }
      }
    }

    if (!lastActivityStr) return 'unknown';

    try {
      const lastActivity = parseISO(lastActivityStr);
      const now = new Date();
      const diffMinutes = (now.getTime() - lastActivity.getTime()) / (1000 * 60);

      if (diffMinutes < 15) return 'online'; // < 15 mins
      if (diffMinutes < 60) return 'warning'; // < 1 hour
      return 'offline';
    } catch (e) {
      return 'unknown';
    }
  };

  // Health summary computed from loaded sensors
  const healthSummary = React.useMemo(() => {
    const counts = { online: 0, warning: 0, offline: 0, unknown: 0 };
    sensors.forEach(s => {
      const st = getStatus(s);
      counts[st as keyof typeof counts] = (counts[st as keyof typeof counts] || 0) + 1;
    });
    return counts;
  }, [sensors]);

  // Extract dynamic measurement attributes (skip structural NGSI-LD fields; see SKIP_KEYS)
  const getDynamicAttrs = (sensor: SensorEntity): { key: string; value: any; observedAt?: string }[] => {
    const attrs: { key: string; value: any; observedAt?: string }[] = [];
    for (const [key, val] of Object.entries(sensor)) {
      if (SKIP_KEYS.has(key)) continue;
      if (val && typeof val === 'object' && 'value' in val) {
        // On a Device only a measurement carries its time; the rest is registration data.
        if (sensor.type === 'Device' && !val.observedAt) continue;
        attrs.push({ key, value: val.value, observedAt: val.observedAt });
      }
    }
    // The statistics of a reading come after the readings themselves
    const isStatistic = (key: string) => /(Min|Max|StdDev)$/.test(key);
    attrs.sort((a, b) => Number(isStatistic(a.key)) - Number(isStatistic(b.key)));
    return attrs.slice(0, 3); // Show max 3 dynamic attributes
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'online': return 'bg-nkz-success-soft text-nkz-success-strong border-nkz-success/30';
      case 'warning': return 'bg-nkz-warning-soft text-nkz-warning-strong border-nkz-warning/30';
      case 'offline': return 'bg-nkz-danger-soft text-nkz-danger-strong border-nkz-danger/30';
      default: return 'bg-nkz-bg-secondary text-nkz-text-secondary border-nkz-border';
    }
  };

  const getStatusLabel = (status: string) => {
    switch (status) {
      case 'online': return t('common.online');
      case 'warning': return t('common.warning');
      case 'offline': return t('common.offline');
      default: return t('common.unknown');
    }
  };
  
  // Convert SensorEntity to UnifiedAsset for modal compatibility
  const sensorToUnifiedAsset = (sensor: SensorEntity): UnifiedAsset => {
    return {
      id: sensor.id,
      type: sensor.type || 'AgriSensor',
      name: sensor.name?.value || sensor.id.split(':').pop() || 'Sensor',
      category: 'sensors',
      status: getStatus(sensor) as any,
      rawEntity: sensor,
      hasLocation: !!sensor.location,
    };
  };
  
  // Handle delete
  const handleDelete = async (sensor: SensorEntity) => {
    const unifiedAsset = sensorToUnifiedAsset(sensor);
    
    // Check dependencies
    const dependencies = await checkDependenciesBatch([unifiedAsset]);
    const isBlocked = shouldBlockDeletion(dependencies);
    
    setDeleteModal({
      entities: [unifiedAsset],
      dependencies,
      isBlocked,
    });
  };
  
  const handleDeleteConfirm = async () => {
    if (!deleteModal) return;
    
    try {
      for (const entity of deleteModal.entities) {
        await api.deleteSDMEntity(entity.type, entity.id);
      }
      
      toastSuccess(`${deleteModal.entities.length} sensor(es) eliminado(s) correctamente`);
      setDeleteModal(null);
      loadSensors(); // Reload list
    } catch (err: any) {
      logger.error('[Sensors] Deleting failed:', err);
      toastError(failureMessage(t, err, t('sensors.delete_error')));
      // The dialog stays open; passing the failure on is what takes it out of «deleting» so the user can retry.
      throw err;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap gap-4 justify-between items-center bg-nkz-surface p-6 rounded-2xl shadow-sm border border-nkz-border">
        <div>
          <h1 className="text-2xl font-bold text-nkz-text-primary flex items-center gap-3">
            <Activity className="w-8 h-8 text-nkz-accent-strong" />
            {t('sensors.title')}
          </h1>
          <p className="text-nkz-muted mt-1">
            {t('sensors.subtitle')}
          </p>
        </div>
        <div className="flex gap-3">
          <Button
            onClick={loadAll}
            className="px-4 py-2.5 bg-nkz-bg-secondary text-nkz-text-secondary rounded-xl hover:bg-nkz-bg-secondary transition flex items-center gap-2 border border-nkz-border font-medium"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            {t('common.refresh')}
          </Button>
          {canEdit && (
            <Button
              onClick={() => setShowWizard(true)}
              className="px-4 py-2.5 bg-nkz-accent-base text-nkz-text-on-accent rounded-xl hover:bg-nkz-accent-strong transition flex items-center gap-2 shadow-lg font-medium"
            >
              <Plus className="w-5 h-5" />
              {t('sensors.new_sensor')}
            </Button>
          )}
        </div>
      </div>

      {loadError && !loading && (
        <div role="alert" className="bg-nkz-danger-soft text-nkz-danger-strong rounded-xl p-4 text-sm">
          {t('sensors.load_error')}
        </div>
      )}

      {/* Health Summary Bar */}
      {!loading && sensors.length > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          <div className="bg-nkz-surface rounded-xl border border-nkz-border p-4 flex items-center gap-3">
            <div className="p-2 bg-nkz-success-soft rounded-lg"><Wifi className="w-5 h-5 text-nkz-success" /></div>
            <div>
              <div className="text-2xl font-bold text-nkz-text-primary">{healthSummary.online}</div>
              <div className="text-xs text-nkz-muted">{t('sensors.online')}</div>
            </div>
          </div>
          <div className="bg-nkz-surface rounded-xl border border-nkz-border p-4 flex items-center gap-3">
            <div className="p-2 bg-nkz-warning-soft rounded-lg"><AlertTriangle className="w-5 h-5 text-nkz-warning" /></div>
            <div>
              <div className="text-2xl font-bold text-nkz-text-primary">{healthSummary.warning}</div>
              <div className="text-xs text-nkz-muted">{t('sensors.intermittent')}</div>
            </div>
          </div>
          <div className="bg-nkz-surface rounded-xl border border-nkz-border p-4 flex items-center gap-3">
            <div className="p-2 bg-nkz-danger-soft rounded-lg"><WifiOff className="w-5 h-5 text-nkz-danger-strong" /></div>
            <div>
              <div className="text-2xl font-bold text-nkz-text-primary">{healthSummary.offline}</div>
              <div className="text-xs text-nkz-muted">{t('sensors.offline')}</div>
            </div>
          </div>
          <div className="bg-nkz-surface rounded-xl border border-nkz-border p-4 flex items-center gap-3">
            <div className="p-2 bg-nkz-bg-secondary rounded-lg"><HelpCircle className="w-5 h-5 text-nkz-muted" /></div>
            <div>
              <div className="text-2xl font-bold text-nkz-text-primary">{healthSummary.unknown}</div>
              <div className="text-xs text-nkz-muted">{t('sensors.no_signal')}</div>
            </div>
          </div>
        </div>
      )}

      {/* Dataloggers: what each one is, and a way to narrow the table to its sensors */}
      {!loading && loggers !== null && loggers.length > 0 && (
        <LoggerStrip
          loggers={loggers}
          sensorCount={sensorCountOf}
          chosen={loggerFilter}
          onChoose={(id) => { setLoggerFilter(id); setPage(0); }}
          canManage={canManageLoggers}
          formatDay={formatDay}
          t={t}
        />
      )}

      {/* Main Grid */}
      <div className="bg-nkz-surface rounded-2xl shadow-sm border border-nkz-border overflow-hidden">
        {/* Toolbar */}
        <div className="p-4 border-b border-nkz-border flex justify-between items-center bg-nkz-bg-secondary/50">
          <div className="relative max-w-md w-full">
            <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 text-nkz-muted w-4 h-4" />
            <Input
              type="text"
              placeholder={t('common.search')}
              value={searchTerm}
              onChange={(e: any) => { setSearchTerm(e.target.value); setPage(0); }}
              className="w-full pl-10 pr-4 py-2 bg-nkz-surface border border-nkz-border rounded-lg focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent text-sm"
            />
          </div>
          <div className="flex items-center gap-4 text-sm text-nkz-muted">
            <span>Total: <strong>{sensors.length}</strong> {t('sensors.devices')}</span>
          </div>
        </div>

        {/* Table */}
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="bg-nkz-bg-secondary border-b border-nkz-border">
              <tr>
                <SortHeader column="name" label={t('sensors.device')} sort={sort} onSort={sortBy} />
                <SortHeader column="logger" label={t('sensors.datalogger')} sort={sort} onSort={sortBy} className="hidden md:table-cell" />
                <SortHeader column="parcel" label={t('sensors.parcel')} sort={sort} onSort={sortBy} className="hidden md:table-cell" />
                <SortHeader column="status" label={t('sensors.status')} sort={sort} onSort={sortBy} />
                <th className="px-6 py-3 text-xs font-semibold text-nkz-muted uppercase tracking-wider">
                  {t('sensors.readings')}
                </th>
                <th className="px-6 py-3 text-xs font-semibold text-nkz-muted uppercase tracking-wider">
                  {t('sensors.battery')}
                </th>
                <SortHeader column="lastSignal" label={t('sensors.last_signal')} sort={sort} onSort={sortBy} />
                <SortHeader column="installed" label={t('sensors.installed')} sort={sort} onSort={sortBy} className="hidden md:table-cell" />
                <th className="px-6 py-3 text-xs font-semibold text-nkz-muted uppercase tracking-wider text-right">
                  {t('common.actions')}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-nkz-border">
              {loading && sensors.length === 0 ? (
                [...Array(5)].map((_, i) => (
                  <tr key={i} className="animate-pulse">
                    <td className="px-6 py-4"><div className="h-4 bg-nkz-surface-sunken rounded w-32"></div></td>
                    <td className="px-6 py-4 hidden md:table-cell"><div className="h-4 bg-nkz-surface-sunken rounded w-20"></div></td>
                    <td className="px-6 py-4 hidden md:table-cell"><div className="h-4 bg-nkz-surface-sunken rounded w-20"></div></td>
                    <td className="px-6 py-4"><div className="h-4 bg-nkz-surface-sunken rounded w-16"></div></td>
                    <td className="px-6 py-4"><div className="h-4 bg-nkz-surface-sunken rounded w-24"></div></td>
                    <td className="px-6 py-4"><div className="h-4 bg-nkz-surface-sunken rounded w-20"></div></td>
                    <td className="px-6 py-4"><div className="h-4 bg-nkz-surface-sunken rounded w-24"></div></td>
                    <td className="px-6 py-4 hidden md:table-cell"><div className="h-4 bg-nkz-surface-sunken rounded w-20"></div></td>
                    <td className="px-6 py-4"></td>
                  </tr>
                ))
              ) : sensors.length === 0 && loadError ? null : sensors.length > 0 && found.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-6 py-16 text-center text-nkz-muted">
                    {t('sensors.no_sensors_found')}
                  </td>
                </tr>
              ) : sensors.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-6 py-16 text-center text-nkz-muted">
                    <Gauge className="w-12 h-12 text-nkz-text-muted mx-auto mb-3" />
                    <p className="font-medium">{t('sensors.empty_title')}</p>
                    <p className="text-sm mt-1 max-w-md mx-auto">
                      {t('sensors.empty_subtitle')}
                    </p>
                    {canEdit && (
                      <Button
                        onClick={() => setShowWizard(true)}
                        className="mt-4 px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition text-sm font-medium inline-flex items-center gap-2"
                      >
                        <Plus className="w-4 h-4" />
                        {t('sensors.new_sensor')}
                      </Button>
                    )}
                  </td>
                </tr>
              ) : (
                shown.map((row) => {
                    const sensor = row.sensor;
                    const status = row.status;
                    const loggerLabel = loggers === null ? t('sensors.unavailable') : row.logger?.name ?? t('sensors.no_datalogger');
                    const battery = batteryPercent(sensor.batteryLevel?.value, sensor.batteryLevel?.unitCode);
                    const lastSignalDate = row.lastSignal;
                    const dynamicAttrs = getDynamicAttrs(sensor);

                    // The whole row opens the sensor; its buttons keep their own action.
                    const openSensor = () => navigate(`/entities?selectedEntity=${encodeURIComponent(sensor.id)}`);
                    return (
                      <tr
                        key={sensor.id}
                        className="hover:bg-nkz-bg-secondary transition group cursor-pointer"
                        tabIndex={0}
                        onClick={openSensor}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' && event.target === event.currentTarget) openSensor();
                        }}
                      >
                        <td className="px-6 py-4">
                          <div className="flex items-center gap-3">
                            <div className="p-2 bg-nkz-accent-soft text-nkz-accent-strong rounded-lg transition">
                              <Gauge className="w-5 h-5" />
                            </div>
                            <div>
                              <div className="font-medium text-nkz-text-primary">
                                {sensor.name?.value || t('sensors.unnamed')}
                              </div>
                              <div className="text-xs text-nkz-muted font-mono mt-0.5" title={sensor.id}>
                                {sensor.id.split(':').pop()?.substring(0, 16)}
                              </div>
                              {/* On a phone the two columns below are folded into the row. */}
                              <div className="md:hidden text-xs text-nkz-muted mt-0.5">{loggerLabel}</div>
                              {row.parcelName && <div className="md:hidden text-xs text-nkz-muted">{row.parcelName}</div>}
                            </div>
                          </div>
                        </td>
                        <td className="px-6 py-4 hidden md:table-cell text-sm text-nkz-text-secondary">
                          {row.logger || loggers === null ? loggerLabel : <span className="text-nkz-muted italic">{loggerLabel}</span>}
                        </td>
                        <td className="px-6 py-4 hidden md:table-cell text-sm text-nkz-text-secondary">
                          {row.parcelName ?? <span className="text-nkz-muted">—</span>}
                        </td>
                        <td className="px-6 py-4">
                          <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium border ${getStatusColor(status)}`}>
                            <span className={`w-1.5 h-1.5 rounded-full mr-1.5 ${status === 'online' ? 'bg-nkz-success animate-pulse' :
                                status === 'warning' ? 'bg-nkz-warning' : 'bg-nkz-text-muted'
                              }`}></span>
                            {getStatusLabel(status)}
                          </span>
                        </td>
                        <td className="px-6 py-4">
                          {dynamicAttrs.length > 0 ? (
                            <div className="flex flex-col gap-1">
                              {dynamicAttrs.map(attr => (
                                <div key={attr.key} className="flex items-center gap-1.5 text-xs">
                                  <Thermometer className="w-3 h-3 text-nkz-muted flex-shrink-0" />
                                  <span className="text-nkz-muted truncate max-w-[80px]" title={attr.key}>{attr.key}:</span>
                                  <span className="font-medium text-nkz-text-primary">
                                    {formatReading(attr.value)}
                                  </span>
                                </div>
                              ))}
                            </div>
                          ) : (
                            <span className="text-nkz-muted text-xs italic">{t('sensors.no_data')}</span>
                          )}
                        </td>
                        <td className="px-6 py-4">
                          {battery !== null ? (
                            <div className="flex items-center gap-2">
                              <Battery className={`w-4 h-4 ${battery > 50 ? 'text-nkz-success-strong' :
                                  battery > 20 ? 'text-nkz-warning-strong' : 'text-nkz-danger-strong'
                                }`} />
                              <span className="text-sm font-medium text-nkz-text-secondary">{battery}%</span>
                              <div className="w-16 h-1.5 bg-nkz-surface-sunken rounded-full overflow-hidden">
                                <div
                                  className={`h-full rounded-full ${battery > 50 ? 'bg-nkz-success' :
                                      battery > 20 ? 'bg-nkz-warning' : 'bg-nkz-danger'
                                    }`}
                                  style={{ width: `${Math.min(100, Math.max(0, battery))}%` }}
                                ></div>
                              </div>
                            </div>
                          ) : (
                            <span className="text-nkz-muted text-xs">-</span>
                          )}
                        </td>
                        <td className="px-6 py-4">
                          {lastSignalDate ? (
                            <div className="flex items-center gap-1.5 text-sm text-nkz-text-secondary">
                              <Calendar className="w-3.5 h-3.5 text-nkz-muted" />
                              <span title={parseISO(lastSignalDate).toLocaleString()}>
                                {formatDistanceToNow(parseISO(lastSignalDate), { addSuffix: true, locale: getDateLocale() })}
                              </span>
                            </div>
                          ) : (
                            <span className="text-nkz-muted text-xs italic">{t('sensors.never')}</span>
                          )}
                        </td>
                        <td className="px-6 py-4 hidden md:table-cell text-sm text-nkz-text-secondary">
                          {row.installed ? formatDay(row.installed) : <span className="text-nkz-muted">—</span>}
                        </td>
                        <td className="px-6 py-4 text-right">
                          <div className="flex items-center justify-end gap-2" onClick={(event) => event.stopPropagation()}>
                            <Button variant="ghost"
                              onClick={openSensor}
                              className="inline-flex items-center gap-1 text-sm font-medium text-nkz-accent-strong hover:text-nkz-text-primary transition px-3 py-1.5 rounded-lg hover:bg-nkz-accent-soft"
                              title={t('sensors.view_on_map')}
                            >
                              <MapPin className="w-4 h-4" />
                            </Button>
                            {canEdit && (
                              <Button variant="ghost"
                                onClick={() => handleDelete(sensor)}
                                className="inline-flex items-center gap-1 text-sm font-medium text-nkz-danger-strong transition px-3 py-1.5 rounded-lg hover:bg-nkz-danger-soft"
                                title={t('common.delete')}
                              >
                                <Trash2 className="w-4 h-4" />
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination Controls */}
        <div className="bg-nkz-surface border-t border-nkz-border px-6 py-4 flex items-center justify-between">
          <div className="flex-1 flex justify-between sm:hidden">
            <Button
              onClick={() => setPage(currentPage > 0 ? currentPage - 1 : 0)}
              disabled={currentPage === 0}
              className="relative inline-flex items-center px-4 py-2 border border-nkz-border text-sm font-medium rounded-md text-nkz-text-secondary bg-nkz-surface hover:bg-nkz-bg-secondary disabled:opacity-50"
            >
              {t('sensors.pagination.previous')}
            </Button>
            <Button
              onClick={() => setPage(currentPage + 1)}
              disabled={(currentPage + 1) * pageSize >= found.length}
              className="ml-3 relative inline-flex items-center px-4 py-2 border border-nkz-border text-sm font-medium rounded-md text-nkz-text-secondary bg-nkz-surface hover:bg-nkz-bg-secondary disabled:opacity-50"
            >
              {t('sensors.pagination.next')}
            </Button>
          </div>
          <div className="hidden sm:flex-1 sm:flex sm:items-center sm:justify-between">
            <div>
              <p className="text-sm text-nkz-text-secondary">
                {t('sensors.pagination.showing', { from: found.length === 0 ? 0 : currentPage * pageSize + 1, to: Math.min((currentPage + 1) * pageSize, found.length), total: found.length })}
              </p>
            </div>
            <div>
              <nav className="relative z-0 inline-flex rounded-md shadow-sm -space-x-px" aria-label="Pagination">
                <Button
                  onClick={() => setPage(currentPage > 0 ? currentPage - 1 : 0)}
                  disabled={currentPage === 0}
                  className="relative inline-flex items-center px-2 py-2 rounded-l-md border border-nkz-border bg-nkz-surface text-sm font-medium text-nkz-muted hover:bg-nkz-bg-secondary disabled:opacity-50"
                >
                  <span className="sr-only">{t('sensors.pagination.previous')}</span>
                  <ChevronLeft className="h-5 w-5" aria-hidden="true" />
                </Button>
                {/* Simplified page numbers - just show current */}
                <span className="relative inline-flex items-center px-4 py-2 border border-nkz-border bg-nkz-surface text-sm font-medium text-nkz-text-secondary">
                  {t('sensors.pagination.page', { page: currentPage + 1 })}
                </span>
                <Button
                  onClick={() => setPage(currentPage + 1)}
                  disabled={(currentPage + 1) * pageSize >= found.length}
                  className="relative inline-flex items-center px-2 py-2 rounded-r-md border border-nkz-border bg-nkz-surface text-sm font-medium text-nkz-muted hover:bg-nkz-bg-secondary disabled:opacity-50"
                >
                  <span className="sr-only">{t('sensors.pagination.next')}</span>
                  <ChevronRight className="h-5 w-5" aria-hidden="true" />
                </Button>
              </nav>
            </div>
          </div>
        </div>
      </div>

      {/* Entity Wizard (Unified Creation Flow) */}
      <EntityWizard
        isOpen={showWizard}
        onClose={() => setShowWizard(false)}
        onSuccess={() => {
          // A new sensor hangs from a datalogger: both lists are read again.
          loadAll();
        }}
        initialEntityType="Device"
      />
      
      {/* Delete Confirmation Modal */}
      {deleteModal && (
        <DeleteConfirmationModal
          entities={deleteModal.entities}
          dependencies={deleteModal.dependencies}
          isBlockedByDependencies={deleteModal.isBlocked}
          isCheckingDependencies={isCheckingDependencies}
          isOpen={!!deleteModal}
          onConfirm={handleDeleteConfirm}
          onCancel={() => setDeleteModal(null)}
        />
      )}
    </div>
  );
};
