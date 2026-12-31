import { type Locale } from 'date-fns';
import { ca, enUS, es, eu, fr, pt } from 'date-fns/locale';

const DATE_FNS_LOCALES: Record<string, Locale> = { ca, es, eu, fr, pt };

/** The date-fns locale of the interface language; English when it has none. */
export function dateFnsLocale(language: string | undefined): Locale {
  return DATE_FNS_LOCALES[(language ?? 'en').slice(0, 2)] ?? enUS;
}

/**
 * The locale to give `Intl` and `toLocale*String` for the interface language.
 * A browser may carry no data for a language (Chrome has none for Basque):
 * Spanish is used then, instead of whatever the browser is set to.
 */
export function intlLocale(language: string | undefined): string {
  const wanted = (language ?? 'en').slice(0, 2);
  try {
    return Intl.DateTimeFormat.supportedLocalesOf([wanted]).length > 0 ? wanted : 'es';
  } catch {
    return 'es';
  }
}
