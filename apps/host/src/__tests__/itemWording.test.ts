/** One word for the generic thing a user creates, in every locale: "elemento" and its equivalents. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const LOCALES = ['es', 'en', 'ca', 'eu', 'fr', 'pt'] as const;
// Administration, datalogger onboarding and the landing (where the word means an organisation) are out of this rule.
const SKIPPED_BLOCKS = new Set(['admin', 'dataloggers', 'landing_v2']);

const OLD_NOUN: Record<(typeof LOCALES)[number], RegExp> = {
  es: /\b(?:entidad(?:es)?|assets?)\b/i,
  en: /\b(?:entit(?:y|ies)|assets?)\b/i,
  ca: /\b(?:entitats?|assets?)\b/i,
  eu: /\b(?:entitate\w*|asset\w*)\b/i,
  fr: /\b(?:entités?|assets?)\b/i,
  pt: /\b(?:entidades?|assets?)\b/i,
};
// "Active" stays as an adjective elsewhere; in the blocks that name the thing itself it must not come back as a noun.
const OLD_ASSET_NOUN = /\b(?:activos?|actius?|aktibo\w*|actifs?|ativos?)\b/i;
const THING_BLOCKS = ['entities.assets.', 'entities.filters.', 'wizard.asset.', 'wizard.assets_browser.', 'wizard.macro.assets.'];

const flatten = (node: unknown, prefix = ''): Array<[string, string]> =>
  typeof node === 'string'
    ? [[prefix, node]]
    : Object.entries((node ?? {}) as Record<string, unknown>).flatMap(([key, value]) =>
        flatten(value, prefix ? `${prefix}.${key}` : key),
      );

const texts = (locale: string): Array<[string, string]> =>
  ['common', 'navigation'].flatMap((file) =>
    flatten(JSON.parse(readFileSync(resolve(__dirname, `../../public/locales/${locale}/${file}.json`), 'utf8')))
      .filter(([key]) => !SKIPPED_BLOCKS.has(key.split('.')[0]))
      .map(([key, value]) => [`${file}:${key}`, value] as [string, string]),
  );

describe('one word for items', () => {
  it.each(LOCALES)('%s: user texts do not say entity or asset', (locale) => {
    const offenders = texts(locale).filter(([, value]) => OLD_NOUN[locale].test(value));
    expect(offenders).toEqual([]);
  });

  it.each(LOCALES)('%s: the item blocks do not use "active" as a noun', (locale) => {
    const offenders = texts(locale).filter(
      ([key, value]) => THING_BLOCKS.some((block) => key.includes(`:${block}`)) && OLD_ASSET_NOUN.test(value),
    );
    expect(offenders).toEqual([]);
  });

  it('the menu entry and the wizard title use the new word', () => {
    const read = (file: string) => JSON.parse(readFileSync(resolve(__dirname, `../../public/locales/es/${file}.json`), 'utf8'));
    expect(read('navigation').entities).toBe('Elementos');
    expect(read('common').wizard.title).toBe('Crear nuevo elemento');
  });
});
