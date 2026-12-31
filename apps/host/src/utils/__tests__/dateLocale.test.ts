/** Dates follow the interface language, not a fixed Spanish format. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { enUS, es, eu, fr } from 'date-fns/locale';
import { dateFnsLocale, intlLocale } from '../dateLocale';

afterEach(() => vi.restoreAllMocks());

describe('dateFnsLocale', () => {
  it('gives the locale of the interface language', () => {
    expect(dateFnsLocale('es')).toBe(es);
    expect(dateFnsLocale('eu')).toBe(eu);
    expect(dateFnsLocale('fr-FR')).toBe(fr);
  });

  it('falls back to English for English, an unknown language or none', () => {
    expect(dateFnsLocale('en')).toBe(enUS);
    expect(dateFnsLocale('xx')).toBe(enUS);
    expect(dateFnsLocale(undefined)).toBe(enUS);
  });
});

describe('intlLocale', () => {
  it('gives the interface language when the browser has data for it', () => {
    expect(intlLocale('en')).toBe('en');
    expect(intlLocale('fr-FR')).toBe('fr');
    expect(new Date(2026, 0, 5).toLocaleDateString(intlLocale('en'), { weekday: 'long' })).toBe('Monday');
  });

  it('uses Spanish when the browser has no data for the language', () => {
    vi.spyOn(Intl.DateTimeFormat, 'supportedLocalesOf').mockReturnValue([]);
    expect(intlLocale('eu')).toBe('es');
  });

  it('uses Spanish when the browser cannot answer', () => {
    vi.spyOn(Intl.DateTimeFormat, 'supportedLocalesOf').mockImplementation(() => { throw new RangeError('bad tag'); });
    expect(intlLocale('eu')).toBe('es');
  });
});
