/** Modules without a page for a user stay out of the menu and of the routes. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { hasModulePage, withModulePage } from '../hiddenModules';

const source = (file: string) => readFileSync(resolve(__dirname, `../../${file}`), 'utf8');

const remoteEntry = '/modules/x/mf-manifest.json';

describe('hasModulePage', () => {
  it('has one: a page of the host, or the one the module serves', () => {
    for (const id of ['weather', 'sensors']) expect(hasModulePage({ id })).toBe(true);
    for (const id of ['cue', 'vegetation-health']) expect(hasModulePage({ id, remoteEntry })).toBe(true);
  });

  it('has none: a catalogue entry with neither, whatever its name', () => {
    for (const id of ['parcels', 'mobile-api', 'entities', 'cue', '']) expect(hasModulePage({ id })).toBe(false);
    expect(hasModulePage({ id: 'cue', remoteEntry: '' })).toBe(false);
  });

  it('has none: the backend-only service and the sample page, even if they bring something', () => {
    for (const id of ['intelligence', 'predictions']) expect(hasModulePage({ id, remoteEntry })).toBe(false);
  });

  it('drops them from a menu list and tolerates a missing list', () => {
    const list = [{ id: 'weather' }, { id: 'intelligence' }, { id: 'parcels' }, { id: 'cue', remoteEntry }];
    expect(withModulePage(list).map((m) => m.id)).toEqual(['weather', 'cue']);
    expect(withModulePage(undefined)).toEqual([]);
    expect(withModulePage(null)).toEqual([]);
  });

  it('every menu and the routes ask it', () => {
    for (const menu of ['components/Navigation.tsx', 'components/layout/MobileDrawer.tsx', 'components/viewer/ViewerHeader.tsx']) {
      expect(source(menu)).toContain('withModulePage(');
    }
    const app = source('App.tsx');
    expect(app).toContain('if (!hasModulePage(module))');
    expect(app).not.toContain('path="/intelligence"');
    expect(app).not.toContain('IntelligenceInfoPage');
  });
});
