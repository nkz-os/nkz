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
let drawn = 0;

beforeEach(() => {
  added = {};
  drawn = 0;
  const viewer = new Proxy({
    entities: {
      add: (o: any) => { drawn += 1; added[o.id] = o; return o; },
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
  (window as any).Cesium = new Proxy({ Viewer, Cartesian2: function (x: number, y: number) { return { x, y }; }, Cartesian3: new Proxy({ fromDegrees: (lng: number, lat: number) => `${lng},${lat}` } as any, { get: (t, key) => t[key] ?? anything() }), Color: { fromCssColorString: (c: string) => c, WHITE: 'white', BLACK: 'black', CYAN: 'cyan' } } as any, { get: (t, key) => t[key] ?? anything() });
});

afterEach(() => {
  cleanup();
  delete (window as any).Cesium;
});

const sensors: any[] = ['a', 'b', 'c'].map((id) => ({
  id, type: 'Device', name: { type: 'Property', value: id.toUpperCase() },
  location: { type: 'GeoProperty', value: { type: 'Point', coordinates: [-2, 42] } },
  ...(id === 'b' ? { icon2d: { value: '/assets/icons/mine.png' } } : {}),
}));
const marks = (...m: [string, 'live' | 'late' | 'old', string][]) => new Map(m.map(([id, band, text]) => [id, { band, text }]));
const map = (sensorMarks?: any) => <CesiumMap sensors={sensors} sensorMarks={sensorMarks} showControls={false} renderMapLayerSlot={false} />;

describe('sensor marks', () => {
  it('colours a sensor by the age of its reading and writes the reading', () => {
    render(map(marks(['a', 'live', 'x: 1 °C'])));
    expect(added['sensor-a'].point.color).toBe('#10B981');
    expect(added['sensor-a'].label.text).toBe('A\nx: 1 °C');
  });

  it('tells an old one without the colour too', () => {
    render(map(marks(['a', 'live', 'x'], ['c', 'old', 'x'])));
    const [live, old] = [added['sensor-a'], added['sensor-c']];
    expect(old.label.text).toMatch(/^! /);
    expect([live.point.outlineColor, old.point.outlineColor]).toEqual(['white', 'black']);
  });

  it('keeps the icon the user picked', () => {
    render(map(marks(['b', 'late', 'x'])));
    expect(added['sensor-b'].billboard.image).toBe('/assets/icons/mine.png');
    expect(added['sensor-b'].point.color).toBe('#F59E0B');
  });

  it('a sensor without a mark stays plain', () => {
    render(map(marks(['a', 'live', 'x'])));
    expect(added['sensor-c'].point.color).toBe('cyan');
    expect(added['sensor-c'].label.text).toBe('C');
  });

  it('piles the labels of sensors at the same point, without moving the sensors', () => {
    render(map(marks(['a', 'live', 'x'], ['b', 'live', 'x'], ['c', 'old', 'x'])));
    // a and c are points (-12), b carries an icon (-36); each one a label higher than the one before.
    expect(['a', 'b', 'c'].map((id) => added[`sensor-${id}`].label.pixelOffset.y)).toEqual([-12, -96, -132]);
    expect(['a', 'b', 'c'].map((id) => added[`sensor-${id}`].position)).toEqual(['-2,42', '-2,42', '-2,42']);
  });

  it('a label alone at its point stays where it was', () => {
    render(map(marks(['c', 'live', 'x'])));
    expect(added['sensor-c'].label.pixelOffset.y).toBe(-12);
  });

  it('a new reading does not redraw the sensors', () => {
    const { rerender } = render(map(marks(['a', 'live', 'x: 1'])));
    const n = drawn;
    rerender(map(marks(['a', 'old', 'x: 2'])));
    expect(drawn).toBe(n);
    expect(added['sensor-a'].label.text).toBe('! A\nx: 2');
  });
});
