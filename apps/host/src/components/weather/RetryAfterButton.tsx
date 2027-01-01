import { useEffect, useState } from 'react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { secondsLeft, type RetryWait } from './weatherReading';

/**
 * Retry button that stays off, counting down, for the wait the service asked
 * for. The clock only enables the button: nothing is asked until it is pressed.
 */
export function RetryAfterButton({ wait, onRetry, size }: { wait: RetryWait | null; onRetry: () => void; size?: 'sm' }) {
  const { t } = useI18n();
  const [now, setNow] = useState(() => Date.now());
  const left = wait ? secondsLeft(wait, now) : 0;
  const waiting = left > 0;
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [waiting]);
  return (
    <Button variant="secondary" size={size} onClick={onRetry} disabled={waiting}>
      {waiting ? t('weather.retry_in', { seconds: left }) : t('retry')}
    </Button>
  );
}
