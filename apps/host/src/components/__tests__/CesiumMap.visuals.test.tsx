/**
 * Every kind of entity on the map is drawn with what the user picked for it: the model, else the
 * icon, else the map's own marker. Cesium is a stub; what is checked is what it is asked to draw.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';

vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));
vi.mock('@/context/ViewerContext', () => ({
  useViewerOptional: () => ({ isViewerReady: true, setIsViewerReady: vi.fn(), setCesiumViewer: vi.fn() }),
}));
vi.mock('@/components/SlotRenderer', () => ({ SlotRenderer: () => null }));
vi.mock('@/components/CesiumStampRenderer', () => ({ CesiumStampRenderer: () => null }));
vi.mock('@/components/MapSearchLupa', () => ({ MapSearchLupa: () => null }));
vi.mock('@/hooks/cesium/useTerrainProvider', () => ({ useTerrainProvider: vi.fn() }));
vi.mock('@/hooks/cesium/use3DTiles', () => ({ use3DTiles: vi.fn() }));
vi.mock('@/hooks/cesium/useEntitySelection', () => ({ useEntitySelection: vi.fn() }));
vi.mock('@/hooks/cesium/useFlyToEntity', () => ({ useFlyToEntity: vi.fn() }));
vi.mock('@/hooks/cesium/useModelPreview', () => ({ useModelPreview: vi.fn() }));
vi.mock('@/hooks/useRegionResolver', () => ({ useRegionResolver: vi.fn() }));
vi.mock('@/hooks/useInitialCameraFraming', () => ({ applyInitialFraming: vi.fn() }));
vi.mock('@/services/parcelApi', () => ({ parcelApi: { getParcels: vi.fn().mockResolvedValue([]) } }));
vi.mock('@/utils/terrain', () => ({ imageryProviderForRegion: vi.fn() }));
vi.mock('cesium/Build/Cesium/Widgets/widgets.css', () => ({}));

import { CesiumMap } from '../CesiumMap';

/* eslint-disable @typescript-eslint/no-explicit-any */
/** Anything Cesium: callable, constructable, every property another one; a read of `then` ends a promise chain. */
function anything(): any {
  return new Proxy(function () {} as any, {
    get: (_t, key) => (typeof key === 'symbol' || key === 'then' ? undefined : anything()),
    set: () => true,
    apply: () => anything(),
    construct: () => anything(),
  });
}

let added: Record<string, any>;

beforeEach(() => {
  added = {};
  const viewer = new Proxy({
    entities: {
      add: (o: any) => { added[o.id] = o; return o; },
      remove: () => true,
      suspendEvents: () => undefined,
      resumeEvents: () => undefined,
      getById: () => undefined,
      removeById: () => true,
      values: [],
    },
    isDestroyed: () => false,
  } as any, { get: (t, key) => (key in t ? t[key] : anything()), set: () => true });
  const Viewer = function () { return viewer; };
  (window as any).Cesium = new Proxy({ Viewer } as any, { get: (t, key) => t[key] ?? anything() });
});

afterEach(() => {
  cleanup();
  delete (window as any).Cesium;
});

const GLB = '/assets/assets-3d/public/model/thing.glb';
const prop = (value: unknown) => ({ type: 'Property', value });
const POINT = { type: 'Point', coordinates: [-2, 42] };
const POLYGON = { type: 'Polygon', coordinates: [[[-2, 42], [-1.9, 42], [-1.9, 42.1], [-2, 42]]] };

// kind, map prop, id of what is drawn, the marker when nothing was picked
const KINDS: Array<[string, string, string, string, unknown?]> = [
  ['machine', 'machines', 'machine-e', 'point'],
  ['animal', 'livestock', 'livestock-e', 'point'],
  ['weather station', 'weatherStations', 'weather-e', 'point'],
  ['robot', 'robots', 'robot-e', 'point'],
  ['sensor', 'sensors', 'sensor-e', 'point'],
  ['farm', 'farms', 'farm-e', 'billboard'],
  ['tree', 'trees', 'tree-e', 'billboard'],
  ['solar device', 'energyTrackers', 'tracker-e-0', 'point'],
  ['building', 'buildings', 'building-e', 'billboard'],
  ['building outline', 'buildings', 'building-e', 'polygon', POLYGON],
];

function draw(mapProp: string, id: string, picked: Record<string, unknown>, location: unknown = POINT) {
  const entity = { id: 'e', type: 'Thing', name: prop('Thing'), location: { type: 'GeoProperty', value: location }, ...picked };
  render(<CesiumMap {...({ [mapProp]: [entity] } as any)} showControls={false} renderMapLayerSlot={false} />);
  return added[id];
}

describe.each(KINDS)('%s on the map', (_kind, mapProp, id, marker, location) => {
  it('draws the model, scaled', () => {
    const drawn = draw(mapProp, id, { ref3DModel: prop(GLB), modelScale: prop(2), icon2d: prop('icon:sun') }, location);
    expect(drawn.model).toMatchObject({ uri: GLB, scale: 2 });
    expect(drawn.billboard).toBeUndefined();
  });

  it('draws the icon', () => {
    const drawn = draw(mapProp, id, { icon2d: prop('/assets/icons/mine.png') }, location);
    expect(drawn.billboard.image).toBe('/assets/icons/mine.png');
    expect(drawn.model).toBeUndefined();
  });

  it('keeps its own marker when nothing was picked, and asks for no missing file', () => {
    const drawn = draw(mapProp, id, {}, location);
    expect(drawn[marker]).toBeDefined();
    expect(drawn.model).toBeUndefined();
    if (drawn.billboard) expect(drawn.billboard.image).toMatch(/^data:/);
  });
});

it.each([['sensors', 'sensor-e', 'Device'], ['robots', 'robot-e', 'ManufacturingMachine']])(
  '%s carry the type the broker holds, for the click', (mapProp, id, type) => {
    expect(draw(mapProp, id, { type }).properties).toEqual({ entityType: type });
  });
