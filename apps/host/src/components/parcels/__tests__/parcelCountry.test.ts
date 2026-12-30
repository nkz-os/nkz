/** The parcel's country comes from the data and is never assumed. */
import { describe, expect, it } from 'vitest';
import { countryLabel, parcelCountry } from '../parcelCountry';

describe('parcelCountry', () => {
  it('takes the country code of the nearest municipality', () => {
    expect(parcelCountry({ country_code: 'ES' }, null)).toBe('ES');
  });

  it('falls back to the parcel address, as a property or as a plain object', () => {
    expect(parcelCountry(null, { address: { value: { addressCountry: 'PT' } } })).toBe('PT');
    expect(parcelCountry({}, { address: { addressCountry: 'France' } })).toBe('France');
  });

  it('prefers the municipality over the address', () => {
    expect(parcelCountry({ country_code: 'FR' }, { address: { value: { addressCountry: 'ES' } } })).toBe('FR');
  });

  it('has no country when the data has none', () => {
    expect(parcelCountry(null, null)).toBeUndefined();
    expect(parcelCountry({ country_code: '' }, { address: { value: {} } })).toBeUndefined();
    expect(parcelCountry({ country_code: 34 }, { address: 'somewhere' })).toBeUndefined();
    // A municipality answered by a server that sends no country code yet.
    expect(parcelCountry({ name: 'Somewhere', province: 'Some province' } as { country_code?: unknown }, {})).toBeUndefined();
  });
});

describe('countryLabel', () => {
  it('names a two-letter code in the language in use', () => {
    expect(countryLabel('ES', 'es')).toBe('España');
    expect(countryLabel('es', 'en')).toBe('Spain');
    expect(countryLabel('PT', 'fr')).toBe('Portugal');
  });

  it('shows a stored name as it is and nothing when there is nothing', () => {
    expect(countryLabel('Portugal', 'es')).toBe('Portugal');
    expect(countryLabel(undefined, 'es')).toBeUndefined();
  });
});
