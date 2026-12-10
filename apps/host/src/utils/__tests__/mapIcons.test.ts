import { describe, it, expect } from 'vitest';
import { getIconDataUri } from '../mapIcons';
import { DEFAULT_ICON_KEYS } from '@/components/EntityWizard/DefaultIconSelector';

describe('map icons', () => {
  it.each(Object.keys(DEFAULT_ICON_KEYS))('can draw the wizard icon %s', (key) => {
    expect(getIconDataUri(`icon:${key}`)).toMatch(/^data:image\/svg\+xml;base64,/);
  });

  it('keeps the white outline of the icon and centres it in its circle', () => {
    const svg = atob(getIconDataUri('icon:sun')!.split(',')[1]);
    expect(svg).toMatch(/<g transform="translate\(8,8\)" fill="none" stroke="white"[^>]*><circle/);
  });
});
