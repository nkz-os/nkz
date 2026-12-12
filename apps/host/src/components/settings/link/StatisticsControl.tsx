import { useTranslation } from 'react-i18next';
import { Checkbox, Select } from '@nekazari/ui-kit';
import { baseOf, BASE_STATISTICS, EXTRA_STATISTICS, withStatistics } from './outputRows';
import { LINK_KEY } from './linkText';

export interface StatisticsControlProps {
  /** Unique per row: ids of the checkboxes. */
  idPrefix: string;
  statistics: string[];
  onChange: (statistics: string[]) => void;
  disabled?: boolean;
}

/** One main value (mean, last or sum; required to save) and independent min, max and stddev. */
export function StatisticsControl({ idPrefix, statistics, onChange, disabled }: StatisticsControlProps) {
  const { t } = useTranslation();
  const base = baseOf(statistics);
  const extras = statistics.filter((s) => (EXTRA_STATISTICS as readonly string[]).includes(s));
  const toggle = (stat: string, on: boolean) =>
    onChange(withStatistics(base, on ? [...extras, stat] : extras.filter((s) => s !== stat)));

  return (
    <div className="flex flex-wrap items-center gap-3">
      <div data-testid={`${idPrefix}-base`} className="w-36">
        <Select
          size="sm"
          value={base}
          placeholder={t(`${LINK_KEY}.place.stat.none`)}
          disabled={disabled}
          onValueChange={(value) => onChange(withStatistics(value, extras))}
          options={BASE_STATISTICS.map((s) => ({ value: s, label: t(`${LINK_KEY}.place.stat.${s}`) }))}
        />
      </div>
      {EXTRA_STATISTICS.map((s) => (
        <Checkbox
          key={s}
          id={`${idPrefix}-${s}`}
          checked={extras.includes(s)}
          disabled={disabled}
          onChange={(on) => toggle(s, on)}
          label={t(`${LINK_KEY}.place.stat.${s}`)}
        />
      ))}
    </div>
  );
}
