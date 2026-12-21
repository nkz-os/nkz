/**
 * Every font-size class of the design tokens must survive `cn` next to a text
 * colour.
 *
 * tailwind-merge reads an unknown `text-*` class as a colour and drops it when
 * the caller adds a real text colour, so the element silently falls back to the
 * inherited size. The scale is registered by hand in the ui-kit; this keeps the
 * list in step with the preset Tailwind consumes.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { cn } from '@nekazari/ui-kit';

const PRESET_PATH = resolve(
  __dirname,
  '../../../../../packages/design-tokens/dist/tailwind-preset.js',
);
interface TailwindPreset {
  theme?: { extend?: { fontSize?: Record<string, unknown> } };
}

function loadFontSizes(): string[] {
  const src = readFileSync(PRESET_PATH, 'utf8');
  const mod: { exports: TailwindPreset } = { exports: {} };
  new Function('module', 'exports', src)(mod, mod.exports);
  return Object.keys(mod.exports.theme?.extend?.fontSize ?? {});
}

describe('ui-kit cn and the token font sizes', () => {
  const sizes = loadFontSizes();

  it('reads the font-size scale from the preset', () => {
    expect(sizes).toContain('nkz-sm');
    expect(sizes).toContain('nkz-field-sm');
  });

  it.each(sizes)('keeps text-%s next to a text colour', (size) => {
    expect(cn(`text-${size}`, 'text-nkz-text-primary').split(' ')).toEqual([
      `text-${size}`,
      'text-nkz-text-primary',
    ]);
  });

  it('still lets a later size replace an earlier one', () => {
    expect(cn('text-nkz-field-sm', 'text-nkz-base')).toBe('text-nkz-base');
  });
});
