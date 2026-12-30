/** Modules without a page for a user stay out of the menu and of the routes. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { isHostHiddenModule } from '../hiddenModules';

const source = (file: string) => readFileSync(resolve(__dirname, `../../${file}`), 'utf8');

describe('isHostHiddenModule', () => {
  it('hides the backend-only service and the sample page, and nothing else', () => {
    expect(isHostHiddenModule('intelligence')).toBe(true);
    expect(isHostHiddenModule('predictions')).toBe(true);
    for (const id of ['weather', 'cue', 'vegetation-health', 'sensors', '']) expect(isHostHiddenModule(id)).toBe(false);
  });

  it('the menu and the routes both ask it', () => {
    expect(source('components/Navigation.tsx')).toContain('!isHostHiddenModule(m.id)');
    const app = source('App.tsx');
    expect(app).toContain('if (isHostHiddenModule(module.id))');
    expect(app).not.toContain('path="/intelligence"');
    expect(app).not.toContain('IntelligenceInfoPage');
  });
});
