/** Modules without a page for a user stay out of the menu and of the routes. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { isHostHiddenModule, withoutHostHidden } from '../hiddenModules';

const source = (file: string) => readFileSync(resolve(__dirname, `../../${file}`), 'utf8');

describe('isHostHiddenModule', () => {
  it('hides the backend-only service and the sample page, and nothing else', () => {
    expect(isHostHiddenModule('intelligence')).toBe(true);
    expect(isHostHiddenModule('predictions')).toBe(true);
    for (const id of ['weather', 'cue', 'vegetation-health', 'sensors', '']) expect(isHostHiddenModule(id)).toBe(false);
  });

  it('drops the hidden ones from a menu list and tolerates a missing list', () => {
    const list = [{ id: 'weather' }, { id: 'intelligence' }, { id: 'predictions' }, { id: 'cue' }];
    expect(withoutHostHidden(list).map((m) => m.id)).toEqual(['weather', 'cue']);
    expect(withoutHostHidden(undefined)).toEqual([]);
    expect(withoutHostHidden(null)).toEqual([]);
  });

  it('every menu and the routes ask it', () => {
    for (const menu of ['components/Navigation.tsx', 'components/layout/MobileDrawer.tsx', 'components/viewer/ViewerHeader.tsx']) {
      expect(source(menu)).toContain('withoutHostHidden(');
    }
    const app = source('App.tsx');
    expect(app).toContain('if (isHostHiddenModule(module.id))');
    expect(app).not.toContain('path="/intelligence"');
    expect(app).not.toContain('IntelligenceInfoPage');
  });
});
