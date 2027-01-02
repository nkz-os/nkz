import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Wind, Droplets, Thermometer, Radio, Cloud, AlertCircle, Loader2, Sprout } from 'lucide-react';
import { readAgroStatus, type AgroRead } from '@/services/agroStatusReads';
import { RetryAfterButton } from '@/components/weather/RetryAfterButton';
import { failureTextKey, judgement, oldReadingAt, sprayingNotes, unknownTextKey } from '@/components/weather/agroLights';
import { useMissingModules } from '@/components/weather/useMissingModules';
import { decimalText } from '@/utils/format';
import { figureName, isComputedSource } from '@/utils/weatherNames';
import { DATE_TIME, SHORT_DAY_TIME, WEEKDAY_DAY, formatDate } from '@/utils/dateLocale';


interface ParcelAgroStatusDetailProps {
  parcelId: string;
}

type Semaphore =
  | 'optimal'
  | 'caution'
  | 'not_suitable'
  | 'too_wet'
  | 'too_dry'
  | 'satisfied'
  | 'alert'
  | 'deficit'
  | 'unknown'
  | 'no_data';

const NOT_APPLICABLE = 'not_applicable';
/** Translation key (under `parcelAgroStatus.`) of each state of each indicator. */
const STATUS_KEY: Record<'spraying' | 'workability' | 'irrigation', Record<Semaphore, string>> = {
  spraying: {
    optimal: 'spraying_optimal',
    caution: 'spraying_caution',
    not_suitable: 'spraying_not_suitable',
    too_wet: NOT_APPLICABLE,
    too_dry: NOT_APPLICABLE,
    satisfied: NOT_APPLICABLE,
    alert: NOT_APPLICABLE,
    deficit: NOT_APPLICABLE,
    unknown: 'unknown',
    no_data: 'no_data',
  },
  workability: {
    optimal: 'workability_optimal',
    too_wet: 'workability_too_wet',
    too_dry: 'workability_too_dry',
    caution: 'workability_caution',
    not_suitable: NOT_APPLICABLE,
    satisfied: NOT_APPLICABLE,
    alert: NOT_APPLICABLE,
    deficit: NOT_APPLICABLE,
    unknown: 'unknown',
    no_data: 'no_data',
  },
  irrigation: {
    satisfied: 'irrigation_satisfied',
    alert: 'irrigation_alert',
    deficit: 'irrigation_deficit',
    optimal: 'irrigation_satisfied',
    caution: 'irrigation_alert',
    not_suitable: 'irrigation_deficit',
    too_wet: 'irrigation_alert',
    too_dry: 'irrigation_deficit',
    unknown: 'unknown',
    no_data: 'no_data',
  },
};
const badgeColor = (value: Semaphore) => {
  switch (value) {
    case 'optimal':
    case 'satisfied':
      return 'bg-nkz-success-soft text-nkz-success-strong border-nkz-success/30';
    case 'caution':
    case 'alert':
      return 'bg-nkz-warning-soft text-nkz-warning-strong border-nkz-warning/30';
    case 'not_suitable':
    case 'too_wet':
    case 'too_dry':
    case 'deficit':
      return 'bg-nkz-danger-soft text-nkz-danger-strong border-nkz-danger/30';
    default:
      return 'bg-nkz-bg-secondary text-nkz-text-secondary border-nkz-border';
  }
};

export const ParcelAgroStatusDetail: React.FC<ParcelAgroStatusDetailProps> = ({ parcelId }) => {
  const { t, i18n } = useTranslation();
  const [read, setRead] = useState<AgroRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  const missingModules = useMissingModules();

  useEffect(() => {
    setRead(null);
    if (!parcelId) return undefined;
    // An answer for the parcel shown before is dropped.
    let current = true;
    readAgroStatus(parcelId).then((answer) => { if (current) setRead(answer); });
    return () => { current = false; };
  }, [parcelId, attempt]);

  const status = read && read.state !== 'none' ? read.status : null;

  if (!read && parcelId) {
    return (
      <div className="flex items-center gap-2 text-nkz-muted text-sm">
        <Loader2 className="w-4 h-4 animate-spin" />
        {t('parcelAgroStatus.loading')}
      </div>
    );
  }

  if (read?.state === 'failed' && !status) {
    return (
      <div className="flex items-center gap-2 text-sm text-nkz-danger-strong bg-nkz-danger-soft border border-nkz-danger/30 rounded px-3 py-2">
        <AlertCircle className="w-4 h-4" />
        <span>{t('parcelAgroStatus.load_error')}</span>
        <RetryAfterButton size="sm" wait={read} onRetry={() => setAttempt((n) => n + 1)} />
      </div>
    );
  }

  if (!status) {
    return (
      <div className="text-sm text-nkz-muted bg-nkz-bg-secondary border border-nkz-border rounded px-3 py-2">
        {t('parcelAgroStatus.empty')}
      </div>
    );
  }

  const { source_confidence, metrics } = status;
  const sources = status.weather?.sources;
  const oldAt = oldReadingAt(status);
  const semaphores = {
    spraying: judgement('spraying', status) as Semaphore,
    workability: judgement('workability', status) as Semaphore,
    irrigation: judgement('irrigation', status) as Semaphore,
  };

  const statusKey = (type: keyof typeof STATUS_KEY, value: Semaphore) => (
    value === 'unknown' ? unknownTextKey(type, status, missingModules) : `parcelAgroStatus.${STATUS_KEY[type][value] || 'unknown'}`
  );

  const detailRow = (
    title: string,
    label: string,
    icon: React.ReactNode,
    badgeClass: string,
    extra?: string
  ) => (
    <div className="flex items-start gap-3">
      <div className={`w-9 h-9 rounded-full border flex items-center justify-center ${badgeClass}`}>
        {icon}
      </div>
      <div className="flex-1">
        <p className="text-sm font-semibold text-nkz-text-primary">{title}</p>
        <p className="text-sm text-nkz-text-secondary">{label}</p>
        {extra && <p className="text-xs text-nkz-muted mt-1">{extra}</p>}
      </div>
    </div>
  );

  return (
    <div className="bg-nkz-surface-sunken border border-nkz-border rounded-lg p-5 space-y-4">
      <div className="flex items-center justify-between mb-2">
        <h4 className="text-base font-bold text-nkz-text-primary flex items-center gap-2">
          <Sprout className="w-5 h-5 text-nkz-success-strong" />
          {t('parcelAgroStatus.title')}
        </h4>
        <div
          className="flex items-center gap-1 text-xs text-nkz-text-secondary bg-nkz-surface px-2 py-1 rounded-full"
          title={source_confidence === 'SENSOR_REAL' ? t('parcelAgroStatus.source_sensor_title') : t('parcelAgroStatus.source_model_title')}
        >
          {source_confidence === 'SENSOR_REAL' ? (
            <>
              <Radio className="w-3 h-3 text-nkz-info" />
              <span>{t('parcelAgroStatus.source_sensor')}</span>
            </>
          ) : (
            <>
              <Cloud className="w-3 h-3 text-nkz-muted" />
              <span>{t('parcelAgroStatus.source_model')}</span>
            </>
          )}
        </div>
      </div>

      {oldAt && (
        <p role="status" className="text-sm font-medium text-nkz-warning-strong">
          {t('weather.reading_from', { date: formatDate(oldAt, i18n?.language, SHORT_DAY_TIME) })}
        </p>
      )}
      {read?.state === 'failed' && (
        <div role="status" className="flex flex-wrap items-center gap-3 text-sm text-nkz-text-secondary">
          <span>{t(failureTextKey(status))}</span>
          <RetryAfterButton size="sm" wait={read} onRetry={() => setAttempt((n) => n + 1)} />
        </div>
      )}

      {/* Expanded metrics grid */}
      <div className="grid grid-cols-1 gap-3 mb-4">
        {detailRow(
          t('weather.agro_panel.spraying'),
          t(statusKey('spraying', semaphores.spraying)),
          <Wind className="w-5 h-5" />,
          badgeColor(semaphores.spraying),
          [
            metrics?.delta_t != null ? `ΔT: ${decimalText(metrics.delta_t, i18n?.language)}°C` : null,
            ...sprayingNotes(status, t, i18n?.language),
          ].filter(Boolean).join(' · ') || undefined
        )}

        {detailRow(
          t('weather.agro_panel.workability'),
          t(statusKey('workability', semaphores.workability)),
          <Droplets className="w-5 h-5" />,
          badgeColor(semaphores.workability),
          metrics?.moisture != null
            ? `${t('weather.agro_panel.soil_moisture')} ${decimalText(metrics.moisture, i18n?.language)}%${
                metrics.workability_source === 'regional_estimate'
                  ? ` · ${t('weather.agro_panel.regional_estimate')}`
                  : ''
              }`
            : undefined
        )}

        {detailRow(
          t('weather.agro_panel.irrigation'),
          t(statusKey('irrigation', semaphores.irrigation)),
          <Thermometer className="w-5 h-5" />,
          badgeColor(semaphores.irrigation),
          metrics?.water_balance != null
            ? [
                t('parcelAgroStatus.water_balance_3d', { value: `${metrics.water_balance > 0 ? '+' : ''}${decimalText(metrics.water_balance, i18n?.language)}` }),
                metrics.balance_until ? t('weather.agro_panel.balance_until', { date: formatDate(`${metrics.balance_until}T00:00:00`, i18n?.language, WEEKDAY_DAY) }) : null,
              ].filter(Boolean).join(' · ')
            : undefined
        )}
      </div>

      {/* Detailed metrics section */}
      {(metrics?.temperature != null || metrics?.humidity != null || metrics?.delta_t != null || metrics?.water_balance != null) && (
        <div className="bg-nkz-surface rounded-lg p-3 border border-nkz-border">
          <p className="text-xs font-semibold text-nkz-text-secondary mb-2">{t('parcelAgroStatus.detailed')}</p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
            {metrics?.temperature != null && (
              <div className="flex justify-between">
                <span className="text-nkz-text-secondary">{figureName(t, 'temperature', isComputedSource(sources?.temperature), 'parcelAgroStatus.temperature')}</span>
                <span className="font-semibold text-nkz-text-primary">{decimalText(metrics.temperature, i18n?.language)}°C</span>
              </div>
            )}
            {metrics?.humidity != null && (
              <div className="flex justify-between">
                <span className="text-nkz-text-secondary">{figureName(t, 'humidity', isComputedSource(sources?.humidity), 'parcelAgroStatus.humidity')}</span>
                <span className="font-semibold text-nkz-text-primary">{decimalText(metrics.humidity, i18n?.language, 0)}%</span>
              </div>
            )}
            {metrics?.delta_t != null && (
              <div className="flex justify-between">
                <span className="text-nkz-text-secondary">{t('weather.agro_panel.delta_t')}</span>
                <span className="font-semibold text-nkz-text-primary">{decimalText(metrics.delta_t, i18n?.language)}°C</span>
              </div>
            )}
            {metrics?.water_balance != null && (
              <div className="flex justify-between">
                <span className="text-nkz-text-secondary">{t('parcelAgroStatus.water_balance')}</span>
                <span className={`font-semibold ${metrics.water_balance >= 0 ? 'text-nkz-success-strong' : 'text-nkz-danger-strong'}`}>
                  {metrics.water_balance > 0 ? '+' : ''}{decimalText(metrics.water_balance, i18n?.language)} mm
                </span>
              </div>
            )}
          </div>
          {status.timestamp && (
            <p className="text-xs text-nkz-muted mt-2 text-right">
              {t('parcelAgroStatus.updated', { when: formatDate(status.timestamp, i18n?.language, DATE_TIME) })}
            </p>
          )}
        </div>
      )}
    </div>
  );
};

