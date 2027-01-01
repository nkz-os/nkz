import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, Radio, Settings } from 'lucide-react';
import { NO_LOGGER, type LoggerSummary } from './sensorList';

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Open on a wide screen; folded on a phone, where the table below has to stay in sight. */
function startsOpen(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true;
  return window.matchMedia('(min-width: 768px)').matches;
}

/**
 * The organisation's dataloggers in one row: what each one is, since when, and how many sensors hang
 * from it. Choosing one narrows the table below to its sensors. One row, scrolled sideways when it
 * does not fit; on a phone it starts folded (one line that names the datalogger chosen), so that the
 * table stays on the first screen.
 */
export const LoggerStrip: React.FC<{
  loggers: LoggerSummary[];
  sensorCount: (loggerId: string) => number;
  chosen: string | null;
  onChoose: (loggerId: string | null) => void;
  canManage: boolean;
  formatDay: (iso: string) => string;
  t: Translate;
}> = ({ loggers, sensorCount, chosen, onChoose, canManage, formatDay, t }) => {
  const orphans = sensorCount(NO_LOGGER);
  const [open, setOpen] = useState(startsOpen);
  const chosenName = chosen === NO_LOGGER ? t('sensors.no_datalogger') : loggers.find((logger) => logger.id === chosen)?.name;
  const chip = (id: string, title: string, detail: string, revoked = false) => {
    const pressed = chosen === id;
    return (
      <button
        key={id}
        type="button"
        aria-pressed={pressed}
        onClick={() => onChoose(pressed ? null : id)}
        className={`shrink-0 text-left rounded-xl border px-3 py-2 transition focus:outline-none focus-visible:ring-2 focus-visible:ring-nkz-accent-base ${
          pressed ? 'border-nkz-accent-base bg-nkz-accent-soft' : 'border-nkz-border bg-nkz-surface hover:bg-nkz-bg-secondary'
        }`}
      >
        <span className="flex items-center gap-2 text-sm font-medium text-nkz-text-primary">
          {title}
          {revoked && (
            <span className="rounded-full bg-nkz-danger-soft px-2 py-0.5 text-xs font-medium text-nkz-danger-strong">
              {t('dataloggers.status.revoked')}
            </span>
          )}
        </span>
        <span className="block text-xs text-nkz-muted">{detail}</span>
      </button>
    );
  };

  return (
    <section aria-label={t('sensors.loggers.title')} className="bg-nkz-surface rounded-2xl shadow-sm border border-nkz-border px-4 py-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="min-w-0 text-sm font-semibold text-nkz-text-primary">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className="flex min-w-0 items-center gap-2 rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-nkz-accent-base"
          >
            {open ? <ChevronDown className="w-4 h-4 shrink-0" aria-hidden="true" /> : <ChevronRight className="w-4 h-4 shrink-0" aria-hidden="true" />}
            <Radio className="w-4 h-4 shrink-0 text-nkz-accent-strong" aria-hidden="true" />
            <span className="shrink-0">{t('sensors.loggers.title')} ({loggers.length})</span>
            {!open && chosenName && <span className="truncate font-normal text-nkz-muted">{chosenName}</span>}
          </button>
        </h2>
        {canManage && (
          <Link to="/settings" className="inline-flex shrink-0 items-center gap-1 text-sm font-medium text-nkz-accent-strong hover:text-nkz-text-primary">
            <Settings className="w-4 h-4" aria-hidden="true" />
            {t('sensors.loggers.manage')}
          </Link>
        )}
      </div>
      {open && (
      <div className="flex gap-2 overflow-x-auto pb-1 mt-3">
        {loggers.map((logger) => chip(
          logger.id,
          logger.name,
          [
            t(`dataloggers.kind.${logger.kind}`),
            t('sensors.loggers.sensor_count', { count: sensorCount(logger.id) }),
            logger.createdAt ? t('sensors.loggers.since', { date: formatDay(logger.createdAt) }) : null,
          ].filter(Boolean).join(', '),
          logger.status === 'revoked',
        ))}
        {orphans > 0 && chip(NO_LOGGER, t('sensors.no_datalogger'), t('sensors.loggers.sensor_count', { count: orphans }))}
      </div>
      )}
    </section>
  );
};
