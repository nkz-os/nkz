import React, { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button, MetricCard, Spinner } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { SensorChart } from './SensorChart';
import { useDeviceReadings } from '@/hooks/useDeviceReadings';
import { ageBand, ageText, formatValue, magnitudeName, newestTime } from '@/utils/deviceMeasurement';
import { DATE_TIME, formatDate } from '@/utils/dateLocale';

/** What a sensor measures now: every magnitude, with the unit and the time its reading carries. */
export const SensorReadings: React.FC<{ deviceId: string }> = ({ deviceId }) => {
  const { t, language } = useI18n();
  const { readings, failed, now, refresh } = useDeviceReadings(deviceId);
  const [chosen, setChosen] = useState<string | null>(null);

  const charted = readings?.filter((r) => typeof r.value === 'number') ?? [];
  const shown = charted.find((r) => r.channel === chosen) ?? charted[0];

  const label = (channel: string) => magnitudeName(t, channel);

  const last = newestTime(readings ?? []);
  const dot = { live: 'bg-nkz-success', late: 'bg-nkz-warning', old: 'bg-nkz-danger' }[ageBand(last, now)];
  const lastAge = ageText(t, last, now);

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-2 text-sm text-nkz-text-secondary">
          {lastAge !== null && <span className={`w-2 h-2 rounded-full ${dot}`} />}
          {lastAge !== null && t('viewer.telemetry.last_reading', { age: lastAge })}
        </span>
        <Button variant="ghost" onClick={() => void refresh()} title={t('refresh')} className="p-1">
          <RefreshCw className="w-4 h-4" />
        </Button>
      </div>
      {failed && <p role="alert" className="text-sm text-nkz-danger-strong">{t('viewer.telemetry.load_error')}</p>}
      {readings === null && !failed && <Spinner />}
      {readings?.length === 0 && <p className="text-sm text-nkz-text-secondary">{t('viewer.telemetry.no_data')}</p>}
      {charted.length > 1 && <p className="text-xs text-nkz-text-secondary">{t('viewer.telemetry.pick_magnitude')}</p>}
      <div className="grid grid-cols-2 gap-2">
        {readings?.map((r) => (
          <div key={r.channel} className="min-w-0 break-words" title={r.observedAt ? formatDate(r.observedAt, language, DATE_TIME) : undefined}>
            <button type="button" onClick={() => setChosen(r.channel)} disabled={typeof r.value !== 'number'}
              aria-pressed={r === shown} className={`w-full text-left rounded-nkz-md ${r === shown ? 'ring-2 ring-nkz-info' : ''}`}>
              <MetricCard label={label(r.channel)} value={formatValue(r.value, language)} unit={r.unit ?? undefined} />
            </button>
            <p className="text-xs text-nkz-text-secondary mt-0.5">{ageText(t, r.observedAt, now) ?? t('viewer.telemetry.no_time')}</p>
          </div>
        ))}
      </div>
      {shown && <SensorChart deviceId={deviceId} reading={shown} name={label(shown.channel)} />}
    </div>
  );
};
