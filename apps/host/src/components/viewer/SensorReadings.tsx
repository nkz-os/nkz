import React from 'react';
import { RefreshCw } from 'lucide-react';
import { Button, MetricCard, Spinner } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { useDeviceReadings } from '@/hooks/useDeviceReadings';
import { DeviceReading, formatValue, readingAge, timeOf } from '@/utils/deviceMeasurement';

const LIVE_MS = 15 * 60_000;
const LATE_MS = 60 * 60_000;

const newest = (readings: DeviceReading[]): string | null =>
  readings.reduce<string | null>((top, r) => (timeOf(r.observedAt) > timeOf(top) ? r.observedAt : top), null);

/** `stemDiameterVariation1` -> `stem Diameter Variation 1`, for a magnitude without a translation. */
const inWords = (name: string) => name.replace(/([a-z])([A-Z0-9])/g, '$1 $2');

/** What a sensor measures now: every magnitude, with the unit and the time its reading carries. */
export const SensorReadings: React.FC<{ deviceId: string }> = ({ deviceId }) => {
  const { t, language } = useI18n();
  const { readings, failed, now, refresh } = useDeviceReadings(deviceId);

  const label = (channel: string) => {
    const key = `viewer.magnitude.${channel}`;
    const name = t(key);
    return name === key ? inWords(channel) : name;
  };

  const ageText = (iso: string | null) => {
    const a = readingAge(iso, now);
    return a && t(`viewer.telemetry.age_${a.key}`, { n: a.n });
  };

  const last = newest(readings ?? []);
  const age = now - timeOf(last);
  const dot = age < LIVE_MS ? 'bg-nkz-success' : age < LATE_MS ? 'bg-nkz-warning' : 'bg-nkz-danger';
  const lastAge = ageText(last);

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-2 text-sm text-slate-600">
          {lastAge !== null && <span className={`w-2 h-2 rounded-full ${dot}`} />}
          {lastAge !== null && t('viewer.telemetry.last_reading', { age: lastAge })}
        </span>
        <Button variant="ghost" onClick={() => void refresh()} title={t('refresh')} className="p-1">
          <RefreshCw className="w-4 h-4" />
        </Button>
      </div>
      {failed && <p role="alert" className="text-sm text-nkz-danger-strong">{t('viewer.telemetry.load_error')}</p>}
      {readings === null && !failed && <Spinner />}
      {readings?.length === 0 && <p className="text-sm text-slate-500">{t('viewer.telemetry.no_data')}</p>}
      <div className="grid grid-cols-2 gap-2">
        {readings?.map((r) => (
          <div key={r.channel} className="min-w-0 break-words" title={r.observedAt ? new Date(r.observedAt).toLocaleString(language) : undefined}>
            <MetricCard label={label(r.channel)} value={formatValue(r.value, language)} unit={r.unit ?? undefined} />
            <p className="text-xs text-slate-500 mt-0.5">{ageText(r.observedAt) ?? t('viewer.telemetry.no_time')}</p>
          </div>
        ))}
      </div>
    </div>
  );
};
