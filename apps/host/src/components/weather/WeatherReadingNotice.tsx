import { AlertCircle, CloudOff } from 'lucide-react';
import { useI18n } from '@/context/I18nContext';
import { SHORT_DAY_TIME, formatDate } from '@/utils/dateLocale';
import { RetryAfterButton } from './RetryAfterButton';
import type { WeatherReading } from './weatherReading';

/**
 * "Could not ask" with one retry button that waits what the service asked for,
 * or "no data since…". Never asks again by itself.
 */
export function WeatherReadingNotice({ reading, onRetry }: { reading: WeatherReading; onRetry: () => void }) {
  const { t, language } = useI18n();

  if (reading.kind === 'failed') {
    return (
      <div role="alert" className="text-center py-12">
        <AlertCircle className="w-16 h-16 text-nkz-danger-strong mx-auto mb-4" />
        <p className="text-nkz-text-secondary mb-4">{t('weather.unavailable')}</p>
        <RetryAfterButton wait={reading} onRetry={onRetry} />
      </div>
    );
  }
  if (reading.kind === 'empty') {
    return (
      <div role="status" className="text-center py-12">
        <CloudOff className="w-16 h-16 text-nkz-muted mx-auto mb-4" />
        <p className="text-nkz-text-secondary">
          {reading.since
            ? t('weather.no_data_since', { date: formatDate(reading.since, language, SHORT_DAY_TIME) })
            : t('weather.no_recent_data')}
        </p>
      </div>
    );
  }
  return null;
}
