import { describe, it, expect } from 'vitest';
import { buildCSS, buildSmallScreenCSS } from '../build-css';
import { profiles, smallScreen } from '../tokens.config';

describe('small screens and touch', () => {
  const css = buildSmallScreenCSS();

  it('fixes the body size at 16px and the control floor at 48px', () => {
    expect(smallScreen.type.base.size).toBe('16px');
    expect(smallScreen.controlMinHeight).toBe('48px');
    expect(smallScreen.fieldMinFontSize).toBe('16px');
  });

  it('keeps the desktop scale untouched: page body stays 14px and the floor is 0px by default', () => {
    // Negative control: outside the media queries nothing changes.
    expect(profiles.page.type.base.size).toBe('14px');
    const outside = css.slice(0, css.indexOf('@media'));
    expect(outside).toContain('--nkz-control-min-h: 0px;');
    expect(outside).toContain('--nkz-field-min-size: 0px;');
    expect(outside).not.toContain('16px');
    expect(outside).not.toContain('48px');
    expect(outside).not.toContain('--nkz-type-');
  });

  it('applies the control and field floors below the breakpoint and on coarse pointers', () => {
    expect(css).toMatch(
      /@media not all and \(min-width: 768px\), \(pointer: coarse\) \{\s*:root \{\s*--nkz-control-min-h: 48px;\s*--nkz-field-min-size: 16px;/
    );
  });

  it('applies the type scale by width only, to page and viewer-light', () => {
    const block = css.slice(css.lastIndexOf('@media'));
    expect(block.startsWith('@media not all and (min-width: 768px) {')).toBe(true);
    expect(block).not.toContain('pointer');
    expect(block).toContain(':root, [data-theme="page"], [data-theme="viewer-light"] {');
    expect(block).toContain('--nkz-type-base-size: 16px;');
    // Negative control: dark and field profiles are not in the selector.
    expect(block).not.toContain('page-dark');
    expect(block).not.toContain('[data-theme="viewer"]');
    expect(block).not.toContain('[data-theme="field"]');
  });

  it('comes after the profile blocks so it wins at equal specificity', () => {
    const full = buildCSS();
    expect(full.indexOf('/* Small screens and touch */')).toBeGreaterThan(full.lastIndexOf('/* field profile */'));
  });
});
