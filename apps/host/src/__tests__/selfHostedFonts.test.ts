/**
 * The portal serves its own fonts: no page asks a third party for one, every
 * file the style sheet names is in the repository, and each family carries its
 * licence next to its files.
 */
import { describe, expect, it } from 'vitest';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const host = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const fontsDir = join(host, 'src', 'fonts');
const read = (...parts: string[]) => readFileSync(join(host, ...parts), 'utf8');

const THIRD_PARTY_FONTS = /fonts\.googleapis\.com|fonts\.gstatic\.com|use\.typekit\.net|fonts\.bunny\.net/;

describe('self-hosted fonts', () => {
  it('asks no third party for a font', () => {
    const sources = {
      'index.html': read('index.html'),
      'src/index.css': read('src', 'index.css'),
      'src/fonts/fonts.css': read('src', 'fonts', 'fonts.css'),
      'design-tokens build-css.ts': readFileSync(resolve(host, '..', '..', 'packages', 'design-tokens', 'src', 'build-css.ts'), 'utf8'),
    };
    for (const [name, text] of Object.entries(sources)) {
      expect(THIRD_PARTY_FONTS.test(text), name).toBe(false);
    }
  });

  it('has every font file the style sheet and the preload name', () => {
    const css = read('src', 'fonts', 'fonts.css');
    const named = [...css.matchAll(/url\('\.\/([^']+\.woff2)'\)/g)].map(m => m[1]);
    expect(named.length).toBeGreaterThan(0);
    for (const file of named) expect(existsSync(join(fontsDir, file)), file).toBe(true);

    const preloads = [...read('index.html').matchAll(/rel="preload"[^>]*href="\/src\/fonts\/([^"]+\.woff2)"/g)].map(m => m[1]);
    expect(preloads.length).toBeGreaterThan(0);
    for (const file of preloads) {
      expect(existsSync(join(fontsDir, file)), file).toBe(true);
      expect(named, 'a preloaded file must be one the style sheet uses').toContain(file);
    }
  });

  it('keeps the Open Font License next to each family', () => {
    const families = readdirSync(fontsDir).filter(name => statSync(join(fontsDir, name)).isDirectory());
    expect(families.length).toBeGreaterThan(0);
    for (const family of families) {
      const licence = join(fontsDir, family, 'OFL.txt');
      expect(existsSync(licence), family).toBe(true);
      expect(readFileSync(licence, 'utf8')).toContain('SIL OPEN FONT LICENSE Version 1.1');
    }
  });

  it('takes every family from the theme variables', () => {
    const css = read('src', 'fonts', 'fonts.css');
    for (const name of ['--nkz-font-sans', '--nkz-font-display', '--nkz-font-mono']) expect(css).toContain(`${name}:`);
    expect(read('tailwind.config.js')).toContain("sans: ['var(--nkz-font-sans)'");
    expect(read('src', 'index.css')).toContain('font-family: var(--nkz-font-sans);');
  });
});
