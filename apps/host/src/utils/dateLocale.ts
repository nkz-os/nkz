import { format, type Locale } from 'date-fns';
import { ca, enUS, es, eu, fr, pt } from 'date-fns/locale';

const DATE_FNS_LOCALES: Record<string, Locale> = { ca, es, eu, fr, pt };

/** The date-fns locale of the interface language; English when it has none. */
export function dateFnsLocale(language: string | undefined): Locale {
  return DATE_FNS_LOCALES[(language ?? 'en').slice(0, 2)] ?? enUS;
}

/**
 * One way of writing a moment: the `Intl` options, and the date-fns pattern used
 * when the browser has no data for the language. In practice that language is
 * Basque, so the patterns follow the order its standard locale data uses
 * (year first, weekday last).
 */
export interface DateStyle {
  intl: Intl.DateTimeFormatOptions;
  pattern: string;
}

export const DATE: DateStyle = { intl: { year: 'numeric', month: 'numeric', day: 'numeric' }, pattern: 'yyyy/M/d' };
export const DATE_TIME: DateStyle = {
  intl: { year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: '2-digit', second: '2-digit' },
  pattern: 'yyyy/M/d H:mm:ss',
};
export const DATE_TIME_MINUTES: DateStyle = {
  intl: { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' },
  pattern: 'yyyy/MM/dd HH:mm',
};
export const TIME_MINUTES: DateStyle = { intl: { hour: '2-digit', minute: '2-digit' }, pattern: 'HH:mm' };
export const TIME_SECONDS: DateStyle = { intl: { hour: '2-digit', minute: '2-digit', second: '2-digit' }, pattern: 'HH:mm:ss' };
export const MEDIUM_DATE: DateStyle = { intl: { day: 'numeric', month: 'short', year: 'numeric' }, pattern: 'yyyy MMM d' };
export const SHORT_DAY_TIME: DateStyle = { intl: { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }, pattern: 'MMM d, HH:mm' };
export const WEEKDAY_DAY: DateStyle = { intl: { weekday: 'short', day: 'numeric' }, pattern: 'd, EEE' };
export const LONG_DAY: DateStyle = { intl: { weekday: 'long', day: 'numeric', month: 'long' }, pattern: 'MMMM d, EEEE' };

function browserHasDataFor(language: string): boolean {
  try {
    return Intl.DateTimeFormat.supportedLocalesOf([language]).length > 0;
  } catch {
    return false;
  }
}

/**
 * A moment written in the interface language.
 * The browser writes it when it has data for the language. When it has none
 * (Chrome and Basque) date-fns writes it with its own locale, so the page does
 * not mix languages; a language neither knows is written in Spanish.
 */
export function formatDate(
  value: Date | string | number,
  language: string | undefined,
  style: DateStyle,
  extra?: Pick<Intl.DateTimeFormatOptions, 'timeZone'>,
): string {
  const date = value instanceof Date ? value : new Date(value);
  const wanted = (language ?? 'en').slice(0, 2);
  const options = { ...style.intl, ...extra };
  if (Number.isNaN(date.getTime())) return date.toLocaleString('es', options);
  if (browserHasDataFor(wanted)) return date.toLocaleString(wanted, options);
  const locale = DATE_FNS_LOCALES[wanted];
  // date-fns has no time zones: a moment pinned to UTC is shifted so its UTC fields are the ones written.
  const shown = extra?.timeZone === 'UTC' ? new Date(date.getTime() + date.getTimezoneOffset() * 60_000) : date;
  return locale ? format(shown, style.pattern, { locale }) : date.toLocaleString('es', options);
}
