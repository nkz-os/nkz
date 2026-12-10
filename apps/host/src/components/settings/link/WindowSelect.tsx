import { useTranslation } from 'react-i18next';
import { Select } from '@nekazari/ui-kit';
import { WINDOW_SECONDS } from './outputRows';
import { LINK_KEY } from './linkText';

export interface WindowSelectProps {
  /** Whole seconds. */
  value: number;
  onChange: (seconds: number) => void;
  disabled?: boolean;
}

function windowLabel(seconds: number, t: (key: string, options?: Record<string, unknown>) => string): string {
  return seconds >= 3600
    ? t(`${LINK_KEY}.place.window_hours`, { count: seconds / 3600 })
    : t(`${LINK_KEY}.place.window_minutes`, { count: seconds / 60 });
}

/** The window over which each statistic is computed; the value sent is always a whole number of seconds. */
export function WindowSelect({ value, onChange, disabled }: WindowSelectProps) {
  const { t } = useTranslation();
  return (
    <div data-testid="place-window" className="w-40">
      <Select
        value={String(value)}
        disabled={disabled}
        onValueChange={(v) => onChange(Number(v))}
        options={WINDOW_SECONDS.map((s) => ({ value: String(s), label: windowLabel(s, t) }))}
      />
    </div>
  );
}
