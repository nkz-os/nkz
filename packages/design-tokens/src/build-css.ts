// build-css.ts — generates tokens.css from tokens.config.ts
// Output: dist/tokens.css with CSS custom properties for each web profile.
// Profiles: page, viewer, viewer-light, field (hmi is JS-only, no CSS emitted).

import { writeFileSync, mkdirSync } from 'fs';
import { profiles, cssProfiles, smallScreen, type TokenProfileDefinition, type TokenProfile } from './tokens.config';

function toVarName(key: string): string {
  // camelCase → kebab-case with --nkz- prefix
  return `--nkz-${key.replace(/([A-Z])/g, '-$1').toLowerCase()}`;
}

/** Tokens cuyo valor NO es hex opaco en algún perfil → no admiten forma de canal. */
const NON_CHANNEL_TOKENS = new Set(['canvas', 'border', 'borderStrong']);

function hexToChannels(hex: string): string | null {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const v = m[1]!;
  return [0, 2, 4].map((i) => parseInt(v.slice(i, i + 2), 16)).join(' ');
}

function profileSelector(name: TokenProfile): string {
  return name === 'page' ? ':root, [data-theme="page"]' : `[data-theme="${name}"]`;
}

function buildProfileCSS(name: TokenProfile, def: TokenProfileDefinition): string {
  const lines: string[] = [];
  const selector = profileSelector(name);

  lines.push(`/* ${name} profile */`);
  lines.push(`${selector} {`);

  // Colors
  for (const [key, value] of Object.entries(def.colors)) {
    if (typeof value === 'string') {
      lines.push(`  ${toVarName(`color-${key}`)}: ${value};`);
      if (!NON_CHANNEL_TOKENS.has(key)) {
        const channels = hexToChannels(value);
        if (channels) lines.push(`  ${toVarName(`color-${key}`)}-rgb: ${channels};`);
      }
    }
  }

  // Type scale
  for (const [size, spec] of Object.entries(def.type)) {
    lines.push(`  ${toVarName(`type-${size}-size`)}: ${spec.size};`);
    lines.push(`  ${toVarName(`type-${size}-line-height`)}: ${spec.lineHeight};`);
    lines.push(`  ${toVarName(`type-${size}-letter-spacing`)}: ${spec.letterSpacing};`);
    lines.push(`  ${toVarName(`type-${size}-weight`)}: ${spec.fontWeight};`);
  }

  // Radii
  for (const [key, value] of Object.entries(def.radii)) {
    lines.push(`  ${toVarName(`radius-${key}`)}: ${value};`);
  }

  // Shadows
  for (const [key, value] of Object.entries(def.shadows)) {
    if (typeof value === 'string') {
      lines.push(`  ${toVarName(`shadow-${key}`)}: ${value};`);
    }
  }

  // Motion
  for (const [key, value] of Object.entries(def.motion)) {
    lines.push(`  ${toVarName(`motion-${key}`)}: ${value};`);
  }

  // Z-index
  for (const [key, value] of Object.entries(def.zIndex)) {
    lines.push(`  ${toVarName(`z-${key}`)}: ${value};`);
  }

  // Space
  for (const [key, value] of Object.entries(def.space)) {
    lines.push(`  ${toVarName(`space-${key}`)}: ${value};`);
  }

  // Glass effect — emitted as CSS custom property consumed by .nkz-glass utility
  lines.push(`  --nkz-glass: ${def.glass};`);

  // Header layout variables (always emitted, shared)
  lines.push(`  --nkz-host-header-h: 56px;`);
  lines.push(`  --nkz-page-header-h: 96px;`);

  lines.push('}');
  lines.push('');
  return lines.join('\n');
}

/**
 * Small-screen type scale and touch control height (see `smallScreen`).
 * Emitted after the profiles so it wins at equal specificity.
 */
export function buildSmallScreenCSS(): string {
  const below = `not all and (min-width: ${smallScreen.minWidthAbove})`;
  const lines: string[] = ['/* Small screens and touch */', ':root {', '  --nkz-control-min-h: 0px;', '  --nkz-field-min-size: 0px;', '}', ''];

  lines.push(`@media ${below}, (pointer: coarse) {`);
  lines.push('  :root {');
  lines.push(`    --nkz-control-min-h: ${smallScreen.controlMinHeight};`);
  lines.push(`    --nkz-field-min-size: ${smallScreen.fieldMinFontSize};`);
  lines.push('  }');
  lines.push('}');
  lines.push('');

  lines.push(`@media ${below} {`);
  lines.push(`  ${smallScreen.profiles.map(profileSelector).join(', ')} {`);
  for (const [size, spec] of Object.entries(smallScreen.type)) {
    lines.push(`    ${toVarName(`type-${size}-size`)}: ${spec.size};`);
    lines.push(`    ${toVarName(`type-${size}-line-height`)}: ${spec.lineHeight};`);
    lines.push(`    ${toVarName(`type-${size}-letter-spacing`)}: ${spec.letterSpacing};`);
    lines.push(`    ${toVarName(`type-${size}-weight`)}: ${spec.fontWeight};`);
  }
  lines.push('  }');
  lines.push('}');
  lines.push('');
  return lines.join('\n');
}

export function buildCSS(): string {
  const parts: string[] = [
    '/* Nekazari Design Tokens — AUTO-GENERATED. Do not edit directly. */',
    '/* Source: packages/design-tokens/src/tokens.config.ts */',
    '',
    '/* Typeface: the host chooses it and serves the files (--nkz-font-sans, --nkz-font-mono). */',
    '/* No font is fetched from here; without a host the system face is used. */',
    ':root {',
    '  font-family: var(--nkz-font-sans, system-ui, -apple-system, sans-serif);',
    '}',
    '',
    'code, pre, .mono {',
    '  font-family: var(--nkz-font-mono, ui-monospace, monospace);',
    '}',
    '',
    '/* Reduced motion — honored by all profiles */',
    '@media (prefers-reduced-motion: reduce) {',
    '  :root {',
    '    --nkz-motion-fast: 0ms;',
    '    --nkz-motion-normal: 0ms;',
    '    --nkz-motion-slow: 0ms;',
    '  }',
    '}',
    '',
  ];

  for (const profile of cssProfiles) {
    parts.push(buildProfileCSS(profile, profiles[profile]));
  }

  parts.push(buildSmallScreenCSS());

  // Glass utility class — components opt in via className="nkz-glass"
  // Applied per-component rather than globally on <html> so only panels
  // that float over Cesium get the expensive backdrop-filter GPU layer.
  parts.push('/* Glass effect — use on panels that float over the map */');
  parts.push('.nkz-glass {');
  parts.push('  backdrop-filter: var(--nkz-glass, none);');
  parts.push('  -webkit-backdrop-filter: var(--nkz-glass, none);');
  parts.push('  border: 1px solid var(--nkz-color-border);');
  parts.push('}');
  parts.push('');

  // Reduced motion: disable glass blur for users who prefer reduced motion
  parts.push('@media (prefers-reduced-motion: reduce) {');
  parts.push('  .nkz-glass {');
  parts.push('    backdrop-filter: none;');
  parts.push('    -webkit-backdrop-filter: none;');
  parts.push('  }');
  parts.push('}');

  return parts.join('\n');
}

// Run as a script (`tsx src/build-css.ts`); importing it for tests writes nothing.
if (process.argv[1]?.endsWith('build-css.ts')) {
  const css = buildCSS();
  mkdirSync('dist', { recursive: true });
  writeFileSync('dist/tokens.css', css);
  console.log(`Generated dist/tokens.css (${(css.length / 1024).toFixed(1)} KB)`);
}
