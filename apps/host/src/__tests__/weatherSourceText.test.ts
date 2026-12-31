import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const locales = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'public', 'locales');
const subtitle = (lang: string): string =>
  JSON.parse(readFileSync(join(locales, lang, 'common.json'), 'utf8')).weather.page_subtitle;

// The weather page mixes model data, the tenant's own stations and sensors:
// its subtitle names no single source.
describe('weather page subtitle', () => {
  it.each(['ca', 'en', 'es', 'eu', 'fr', 'pt'])('%s names no single data source', (lang) => {
    expect(subtitle(lang)).not.toMatch(/AEMET|Open-Meteo/i);
    expect(subtitle(lang).length).toBeGreaterThan(10);
  });
});
