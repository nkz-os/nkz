/** Dates follow the interface language, also when the browser has no data for it. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { enUS, es, eu, fr } from 'date-fns/locale';
import { DATE, DATE_TIME, LONG_DAY, MEDIUM_DATE, TIME_MINUTES, WEEKDAY_DAY, dateFnsLocale, formatDate } from '../dateLocale';

afterEach(() => vi.restoreAllMocks());

/** A browser like Chrome: data for Spanish and English, none for Basque. */
const browserWithoutBasque = () =>
  vi.spyOn(Intl.DateTimeFormat, 'supportedLocalesOf').mockImplementation((tags) => ([] as string[]).concat(tags as string[]).filter((tag) => tag !== 'eu'));

const moment = new Date(2027, 0, 5, 9, 7, 3); // a Tuesday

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

describe('formatDate', () => {
  it('writes in the interface language when the browser has data for it', () => {
    expect(formatDate(moment, 'en', LONG_DAY)).toBe('Tuesday, January 5');
    expect(formatDate(moment, 'es', LONG_DAY)).toBe('martes, 5 de enero');
    expect(formatDate(moment, 'en', DATE)).toBe(moment.toLocaleDateString('en'));
    expect(formatDate(moment, 'en', DATE_TIME)).toBe(moment.toLocaleString('en'));
    expect(formatDate(moment.toISOString(), 'es', TIME_MINUTES)).toBe('09:07');
  });

  it('writes Basque with date-fns when the browser has no data for it', () => {
    browserWithoutBasque();
    expect(formatDate(moment, 'eu', LONG_DAY)).toBe('urtarrila 5, asteartea');
    expect(formatDate(moment, 'eu', WEEKDAY_DAY)).toBe('5, ast');
    expect(formatDate(moment, 'eu', TIME_MINUTES)).toBe('09:07');
    expect(formatDate(moment, 'eu', DATE)).toBe('2027/1/5');
    expect(formatDate(moment, 'eu', DATE_TIME)).toBe('2027/1/5 9:07:03');
    expect(formatDate(moment, 'eu', MEDIUM_DATE)).toBe('2027 urt 5');
  });

  it('still uses the browser for the languages it knows', () => {
    browserWithoutBasque();
    expect(formatDate(moment, 'es', LONG_DAY)).toBe('martes, 5 de enero');
  });

  it('writes a language nobody knows in Spanish', () => {
    vi.spyOn(Intl.DateTimeFormat, 'supportedLocalesOf').mockReturnValue([]);
    expect(formatDate(moment, 'xx', LONG_DAY)).toBe('martes, 5 de enero');
  });

  it('keeps a moment pinned to UTC on its UTC day in both paths', () => {
    const lateUtc = new Date(Date.UTC(2027, 0, 5, 23, 30));
    expect(formatDate(lateUtc, 'en', MEDIUM_DATE, { timeZone: 'UTC' })).toBe('Jan 5, 2027');
    browserWithoutBasque();
    expect(formatDate(lateUtc, 'eu', MEDIUM_DATE, { timeZone: 'UTC' })).toBe('2027 urt 5');
  });

  it('does not throw on something that is not a date', () => {
    browserWithoutBasque();
    expect(formatDate('not a date', 'eu', DATE)).toBe('Invalid Date');
  });
});
