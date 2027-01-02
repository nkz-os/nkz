// =============================================================================
// Dashboard — Nekazari Platform
// =============================================================================
// Operational view: weather + agroclimate, active risks, entity inventory.
// All data is real. No hardcoded content.

import React, { useState, useCallback, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useI18n } from '@/context/I18nContext';
import { Layout } from '@/components/Layout';
import { WeatherWidget, type CurrentConditions } from '@/components/WeatherWidget';
import { WeatherAgroPanel } from '@/components/WeatherAgroPanel';
import { WeatherPageScope } from '@/components/weather/WeatherPageScope';
import { PlanSummaryCard } from '@/components/dashboard/PlanSummaryCard';
import { ProgressBar } from '@/components/dashboard/ProgressBar';
import { MetricCard } from '@/components/dashboard/MetricCard';
import { TenantInfoWidget } from '@/components/dashboard/TenantInfoWidget';
import { EnvironmentalSensorsCard } from '@/components/dashboard/EnvironmentalSensorsCard';
import { AgriculturalMachinesCard } from '@/components/dashboard/AgriculturalMachinesCard';
import { LivestockCard } from '@/components/dashboard/LivestockCard';
import { WeatherStationsCard } from '@/components/dashboard/WeatherStationsCard';
import { ParcelsOverviewCard } from '@/components/dashboard/ParcelsOverviewCard';
import { FirstStepsCard } from '@/components/dashboard/FirstStepsCard';
import { firstSteps, firstStepsHidden, hideFirstSteps } from '@/components/dashboard/firstSteps';
import { useDashboardData, type DashboardCall } from '@/hooks/dashboard/useDashboardData';
import { LoadFailedCard, RefreshFailedNote } from '@/components/dashboard/LoadFailedCard';
import { useModuleStatus } from '@/hooks/useModuleStatus';
import { ActivateModuleHere } from '@/components/modules/ActivateModuleHere';
import { WEATHER_MODULE_ID, WEATHER_PATH, useWeatherActivationTexts } from '@/components/modules/WeatherNotActive';
import { getExpirationAlert } from '@/utils/keycloakHelpers';
import {
  Bot,
  Gauge,
  MapPin,
  Activity,
  TrendingUp,
  AlertCircle,
  Layers,
} from 'lucide-react';
import { EntityWizard } from '@/components/EntityWizard';
import { newParcelPath } from '@/components/EntityWizard/parcelEntry';
import { SlotRegistryProvider } from '@/context/SlotRegistry';
import { SlotRenderer } from '@/components/SlotRenderer';
import { Button } from '@nekazari/ui-kit';
import { DATE, TIME_MINUTES, formatDate } from '@/utils/dateLocale';
import { lastSignalOf, statusOf } from '@/pages/sensors/sensorList';

export const DashboardImproved: React.FC = () => {
  const navigate = useNavigate();
  const { hasAnyRole, user } = useAuth();
  const { t, language } = useI18n();

  const canManageDevices = hasAnyRole(['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant']);

  const {
    robots, sensors, parcels, machines, livestock, weatherStations,
    isLoading, expirationInfo, tenantUsage, loadData, failed, loaded, retryFailed
  } = useDashboardData();

  // The header repeats what the weather card shows; the card is the only one that asks for it.
  const [currentWeather, setCurrentWeather] = useState<CurrentConditions>(
    { state: 'loading', tempC: null, windKmh: null, precipMm: null });
  const [weatherReload, setWeatherReload] = useState(0);
  const retryWeather = useCallback(() => setWeatherReload((n) => n + 1), []);
  const [showEntityWizard, setShowEntityWizard] = useState(false);
  const [wizardInitialType, setWizardInitialType] = useState<string | undefined>(undefined);

  const openWizard = useCallback((entityType: string) => {
    setWizardInitialType(entityType);
    setShowEntityWizard(true);
  }, []);

  // A parcel is drawn on the 3D map, over its aerial imagery: go there.
  const createParcel = useCallback(() => navigate(newParcelPath('dashboard')), [navigate]);

  const canManageUsers = hasAnyRole(['PlatformAdmin', 'TenantAdmin']);
  const [stepsHidden, setStepsHidden] = useState(() => firstStepsHidden(user?.tenant, user?.id));
  useEffect(() => {
    setStepsHidden(firstStepsHidden(user?.tenant, user?.id));
  }, [user?.tenant, user?.id]);
  const hideSteps = useCallback(() => {
    hideFirstSteps(user?.tenant, user?.id);
    setStepsHidden(true);
  }, [user?.tenant, user?.id]);

  const activeRobots = robots.filter(r => r.status?.value === 'working').length;

  // Same rule as the Sensors page: the sensor sent something in the last minutes.
  const onlineSensors = sensors.filter((sensor) => statusOf(lastSignalOf(sensor)) === 'online').length;

  const usageStats = tenantUsage?.usage;
  const robotLimit = tenantUsage?.limits?.maxRobots ?? null;
  const sensorLimit = tenantUsage?.limits?.maxSensors ?? null;
  const areaLimit = tenantUsage?.limits?.maxAreaHectares ?? null;
  const lastUsageUpdate = tenantUsage?.timestamp;

  const totalEntities =
    robots.length + sensors.length + parcels.length +
    machines.length + livestock.length + weatherStations.length;
  // down: failed and never answered, so there is nothing to show (never a zero).
  // stale: failed after a good answer, so the last good data stays on screen.
  const down = (call: DashboardCall) => failed[call] && !loaded[call];
  const stale = (...calls: DashboardCall[]) => calls.some((call) => failed[call] && loaded[call]);
  const UNKNOWN = '—';
  const count = (call: DashboardCall, value: number) => (down(call) ? UNKNOWN : value);
  const anyListFailed =
    down('robots') || down('sensors') || down('parcels') ||
    down('machines') || down('livestock') || down('weatherStations');

  const weatherModule = useModuleStatus(WEATHER_MODULE_ID);
  const weatherTexts = useWeatherActivationTexts();
  const startingSteps = firstSteps({
    isLoading,
    parcels: { loaded: loaded.parcels, failed: failed.parcels, count: parcels.length },
    sensors: { loaded: loaded.sensors, failed: failed.sensors, count: sensors.length },
    weather: currentWeather.state,
    weatherModule,
    hidden: stepsHidden,
  });

  const expirationAlert = getExpirationAlert(expirationInfo, {
    roles: user?.roles,
    tenantId: user?.tenant ?? null,
  });

  return (
    <Layout className="host-layout-protected">
      <SlotRegistryProvider>

        {/* ── Expiration alert ───────────────────────────────────────────── */}
        {expirationAlert && (
          <div className={`mb-6 p-4 rounded-lg border ${expirationAlert.color} flex items-center justify-between`}>
            <div className="flex items-center">
              <AlertCircle className="h-5 w-5 mr-3 flex-shrink-0" />
              <p className="font-medium">{t(expirationAlert.i18nKey, expirationAlert.i18nValues)}</p>
              {expirationInfo?.expires_at && (
                <span className="ml-2 text-sm opacity-75">
                  {t('dashboard.expiration_date', { date: formatDate(expirationInfo.expires_at, language, DATE) })}
                </span>
              )}
            </div>
            <a
              href="/settings"
              className="px-4 py-2 bg-nkz-surface rounded-md hover:bg-nkz-bg-secondary transition font-medium text-sm text-nkz-text-primary flex-shrink-0 ml-4"
            >
              {t('dashboard.renew_subscription')}
            </a>
          </div>
        )}

        {/* ── Tenant header ──────────────────────────────────────────────── */}
        <TenantInfoWidget weather={currentWeather} onRetryWeather={retryWeather} />

        {/* ── First steps of an account that is starting ─────────────────── */}
        {startingSteps && (
          <FirstStepsCard
            steps={startingSteps}
            canConnectSensor={canManageDevices}
            canInviteTeam={canManageUsers}
            onCreateParcel={createParcel}
            onSeeWeather={() => navigate(WEATHER_PATH)}
            onConnectSensor={() => navigate('/sensors')}
            onInviteTeam={() => navigate('/settings')}
            onHide={hideSteps}
          />
        )}

        {/* ── KPI row ────────────────────────────────────────────────────── */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
          <MetricCard
            title={t('dashboard.registered_parcels')}
            value={count('parcels', parcels.length)}
            description={t('dashboard.monitoring')}
            icon={MapPin}
            accentIcon={TrendingUp}
            footer={usageStats && areaLimit
              ? t('dashboard.area', { current: usageStats.areaHectares.toFixed(1), limit: areaLimit.toString() })
              : undefined}
          >
            {usageStats && areaLimit ? (
              <ProgressBar
                value={usageStats.areaHectares}
                max={areaLimit}
                label={t('dashboard.area_label', { area: usageStats.areaHectares.toFixed(1) })}
                showLabel
                labelClassName="text-nkz-text-secondary text-xs"
                valueClassName="text-nkz-text-primary font-semibold"
                barClassName="bg-nkz-accent-base"
              />
            ) : null}
          </MetricCard>

          <MetricCard
            title={t('dashboard.active_sensors')}
            value={count('sensors', onlineSensors)}
            description={down('sensors') ? t('dashboard.load_failed') : t('dashboard.sensors_online_of', { total: String(sensors.length) })}
            icon={Gauge}
            accentIcon={Activity}
            footer={usageStats && sensorLimit ? t('dashboard.capacity', { current: String(usageStats.sensors), limit: String(sensorLimit) }) : undefined}
          >
            {usageStats && sensorLimit ? (
              <ProgressBar
                value={usageStats.sensors}
                max={sensorLimit}
                label={`${usageStats.sensors}/${sensorLimit}`}
                showLabel
                labelClassName="text-nkz-text-secondary text-xs"
                valueClassName="text-nkz-text-primary font-semibold"
                barClassName="bg-nkz-accent-base"
              />
            ) : null}
          </MetricCard>

          <MetricCard
            title={t('dashboard.total_robots')}
            value={count('robots', robots.length)}
            description={down('robots') ? t('dashboard.load_failed') : t('dashboard.active_count', { count: String(activeRobots) })}
            icon={Bot}
            accentIcon={Activity}
            footer={usageStats && robotLimit ? t('dashboard.capacity', { current: String(usageStats.robots), limit: String(robotLimit) }) : undefined}
          >
            {usageStats && robotLimit ? (
              <ProgressBar
                value={usageStats.robots}
                max={robotLimit}
                label={`${usageStats.robots}/${robotLimit}`}
                showLabel
                labelClassName="text-nkz-text-secondary text-xs"
                valueClassName="text-nkz-text-primary font-semibold"
                barClassName="bg-nkz-accent-base"
              />
            ) : null}
          </MetricCard>

          <MetricCard
            title={t('dashboard.registered_entities')}
            value={isLoading ? '…' : anyListFailed ? UNKNOWN : totalEntities}
            description={anyListFailed ? t('dashboard.load_failed') : t('dashboard.entities_summary', { parcels: String(parcels.length), sensors: String(sensors.length), robots: String(robots.length) })}
            icon={Layers}
            footer={lastUsageUpdate
              ? t('dashboard.updated_at', { time: formatDate(lastUsageUpdate, language, TIME_MINUTES) })
              : undefined}
          >
            <Button variant="ghost"
              onClick={() => navigate('/entities')}
              className="text-xs text-nkz-accent-strong hover:text-nkz-text-primary underline underline-offset-2 transition"
            >
              {t('dashboard.view_all_entities')}
            </Button>
          </MetricCard>
        </div>

        {/* ── Weather (main) ──────────────────────────────────────────────── */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-6">
          {/* Left: weather stacked */}
          <div className="lg:col-span-3 flex flex-col gap-6">
            <WeatherPageScope>
              <WeatherWidget onCurrentChange={setCurrentWeather} reloadSignal={weatherReload} />
              {/* The first steps, while on screen, already offer it */}
              {weatherModule === 'missing' && !isLoading && !startingSteps && (
                <ActivateModuleHere
                  moduleId={WEATHER_MODULE_ID}
                  texts={{ ...weatherTexts, intro: `${t('activate_module.weather.title')}. ${weatherTexts.intro}` }}
                  className="rounded-2xl border border-nkz-border bg-nkz-surface p-4"
                />
              )}
              <WeatherAgroPanel />
            </WeatherPageScope>
          </div>
        </div>

        {/* ── Sensors + Parcels ──────────────────────────────────────────── */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-6">
          {down('sensors') ? (
            <LoadFailedCard title={t('dashboard.environmental_sensors')} onRetry={retryFailed} />
          ) : (
            <div>
              <EnvironmentalSensorsCard
                sensors={sensors}
                canManageDevices={canManageDevices}
                onOpenWizard={openWizard}
              />
              {stale('sensors') && <RefreshFailedNote onRetry={retryFailed} />}
            </div>
          )}
          {down('parcels') ? (
            <LoadFailedCard title={t('dashboard.registered_parcels')} onRetry={retryFailed} />
          ) : (
            <div>
              <ParcelsOverviewCard parcels={parcels} onAdd={createParcel} />
              {stale('parcels') && <RefreshFailedNote onRetry={retryFailed} />}
            </div>
          )}
        </div>

        {/* ── Machines + Livestock + Weather Stations ────────────────────── */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-6">
          {down('machines') ? (
            <LoadFailedCard title={t('dashboard.machines.title')} onRetry={retryFailed} />
          ) : (
            <div>
              <AgriculturalMachinesCard
                machines={machines}
                canManageDevices={canManageDevices}
                onOpenWizard={openWizard}
              />
              {stale('machines') && <RefreshFailedNote onRetry={retryFailed} />}
            </div>
          )}
          {down('livestock') ? (
            <LoadFailedCard title={t('dashboard.livestock.title')} onRetry={retryFailed} />
          ) : (
            <div>
              <LivestockCard
                livestock={livestock}
                canManageDevices={canManageDevices}
                onOpenWizard={openWizard}
              />
              {stale('livestock') && <RefreshFailedNote onRetry={retryFailed} />}
            </div>
          )}
          {down('weatherStations') ? (
            <LoadFailedCard title={t('dashboard.weather.title')} onRetry={retryFailed} />
          ) : (
            <div>
              <WeatherStationsCard
                weatherStations={weatherStations}
                canManageDevices={canManageDevices}
                onOpenWizard={openWizard}
              />
              {stale('weatherStations') && <RefreshFailedNote onRetry={retryFailed} />}
            </div>
          )}
        </div>

        {/* ── Plan & limits ──────────────────────────────────────────────── */}
        <div className="mb-6">
          {down('expiration') || down('usage') ? (
            <LoadFailedCard title={t('dashboard.plan.title')} onRetry={retryFailed} />
          ) : (
            <div>
              <PlanSummaryCard
                planType={tenantUsage?.limits?.planType || expirationInfo?.plan}
                daysRemaining={expirationInfo?.days_remaining ?? null}
                expiresAt={expirationInfo?.expires_at ?? null}
                limits={tenantUsage?.limits}
                usage={usageStats}
                updatedAt={lastUsageUpdate}
              />
              {stale('expiration', 'usage') && <RefreshFailedNote onRetry={retryFailed} />}
            </div>
          )}
        </div>

        {/* ── Module dashboard widgets ───────────────────────────────────── */}
        <SlotRenderer
          slot="dashboard-widget"
          className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-6"
        />

        {/* ── Entity wizard ──────────────────────────────────────────────── */}
        <EntityWizard
          isOpen={showEntityWizard}
          onClose={() => setShowEntityWizard(false)}
          initialEntityType={wizardInitialType}
          onSuccess={loadData}
        />

      </SlotRegistryProvider>
    </Layout>
  );
};
