import { formatDistanceToNow, isValid, parseISO } from 'date-fns';
import { dateFnsLocale } from '@/utils/dateLocale';

/** «5 minutes ago» in the interface language, or null when `iso` is not a date. */
export function relativeTime(iso: string, language: string | undefined): string | null {
  const when = parseISO(iso);
  if (!isValid(when)) return null;
  return formatDistanceToNow(when, { addSuffix: true, locale: dateFnsLocale(language) });
}
