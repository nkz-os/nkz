import { formatDistanceToNow, isValid, parseISO, type Locale } from 'date-fns';
import { ca, enUS, es, eu, fr, pt } from 'date-fns/locale';

const DATE_LOCALES: Record<string, Locale> = { ca, es, eu, fr, pt };

/** «5 minutes ago» in the interface language, or null when `iso` is not a date. */
export function relativeTime(iso: string, language: string | undefined): string | null {
  const when = parseISO(iso);
  if (!isValid(when)) return null;
  const locale = DATE_LOCALES[(language ?? 'en').slice(0, 2)] ?? enUS;
  return formatDistanceToNow(when, { addSuffix: true, locale });
}
