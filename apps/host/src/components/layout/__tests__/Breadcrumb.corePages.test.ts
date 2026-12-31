/** A core page that is not in the menu shows its translated name in the breadcrumb, not its address. */
import { describe, expect, it } from 'vitest';
import { generateBreadcrumbsFromPath } from '../breadcrumbPath';

const last = (path: string) => generateBreadcrumbsFromPath(path).pop();

describe('breadcrumb of core pages without a menu entry', () => {
  it.each([
    ['/weather', 'navigation.weather'],
    ['/sensors', 'navigation.sensors'],
    ['/parcels', 'navigation.parcels'],
    ['/settings', 'navigation.settings'],
  ])('%s is named by a text key', (path, key) => {
    expect(last(path)).toMatchObject({ label: key, path });
  });

  it('a page nobody knows keeps its segment, capitalized', () => {
    expect(last('/some-new-page')).toMatchObject({ label: 'Some new page', path: '/some-new-page' });
  });

  it('a page in the menu keeps the name the menu gives it', () => {
    expect(last('/entities')).toMatchObject({ label: 'navigation.entities', path: '/entities' });
  });
});
