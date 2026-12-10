import { describe, it, expect } from 'vitest';
import { applyEntityVisual, resolveEntityVisual } from '../entityVisual';

const GLB = '/assets/assets-3d/public/model/robot.glb';

// Just enough Cesium to see what the map would hand to it.
const Cesium = {
  Cartesian2: class {
    constructor(public x: number, public y: number) {}
  },
  Cartesian3: { fromDegrees: (lon: number, lat: number, h: number) => ({ lon, lat, h }) },
  Math: { toRadians: (d: number) => (d * Math.PI) / 180 },
  HeadingPitchRoll: class {
    constructor(public heading: number, public pitch: number, public roll: number) {}
  },
  Transforms: { headingPitchRollQuaternion: (position: unknown, hpr: unknown) => ({ position, hpr }) },
  VerticalOrigin: { BOTTOM: 'bottom' },
};
const position = { lon: -2, lat: 42 };
const apply = (entity: unknown, options: Record<string, any> = {}, extra = {}) => {
  const kind = applyEntityVisual(Cesium, options, entity, { position, heightReference: 'clamp', ...extra });
  return { kind, options };
};

describe('resolveEntityVisual', () => {
  it.each([
    ['keyValues', { ref3DModel: GLB, modelScale: 2, modelRotation: [90, 10, 5] }],
    ['normalized', {
      ref3DModel: { type: 'Property', value: GLB },
      modelScale: { type: 'Property', value: 2 },
      modelRotation: { type: 'Property', value: [90, 10, 5] },
    }],
  ])('reads a %s model with its scale and rotation', (_form, entity) => {
    expect(resolveEntityVisual(entity)).toEqual({ kind: 'model', url: GLB, scale: 2, rotation: [90, 10, 5] });
  });

  it('prefers the model over the icon', () => {
    expect(resolveEntityVisual({ ref3DModel: GLB, icon2d: 'icon:sun' }).kind).toBe('model');
  });

  it.each([0, -1, NaN, 'x', null])('takes scale 1 instead of %s', (modelScale) => {
    expect(resolveEntityVisual({ ref3DModel: GLB, modelScale })).toMatchObject({ scale: 1 });
  });

  it('reads the older model attributes', () => {
    expect(resolveEntityVisual({ model3d: GLB })).toMatchObject({ kind: 'model', url: GLB });
    expect(resolveEntityVisual({ model3DUrl: GLB })).toMatchObject({ kind: 'model', url: GLB });
  });

  it.each([
    ['icon2d', { icon2d: 'icon:sun' }],
    ['icon2d normalized', { icon2d: { type: 'Property', value: 'icon:sun' } }],
    ['icon, as robot provisioning stores it', { icon: 'icon:bot' }],
  ])('reads the picked icon from %s', (_name, entity) => {
    const v = resolveEntityVisual(entity);
    expect(v.kind).toBe('icon');
    expect((v as { image: string }).image).toMatch(/^data:image\/svg\+xml;base64,/);
  });

  it('keeps an uploaded icon file', () => {
    expect(resolveEntityVisual({ icon2d: '/assets/icons/mine.png' })).toEqual({ kind: 'icon', image: '/assets/icons/mine.png' });
  });

  it('has nothing to draw without a model or a known icon', () => {
    expect(resolveEntityVisual({})).toEqual({ kind: 'none' });
    expect(resolveEntityVisual({ icon2d: 'icon:no-such-icon' })).toEqual({ kind: 'none' });
  });
});

describe('applyEntityVisual', () => {
  it('draws the model, oriented by heading first, and leaves the status point', () => {
    const { kind, options } = apply({ ref3DModel: GLB, modelScale: 3, modelRotation: [90, 0, 0] }, { point: {} });
    expect(kind).toBe('model');
    expect(options.model).toMatchObject({ uri: GLB, scale: 3, heightReference: 'clamp' });
    expect(options.orientation.hpr).toMatchObject({ heading: Math.PI / 2, pitch: 0, roll: 0 });
    expect(options.position).toBe(position);
    expect(options.point).toBeDefined();
  });

  it('replaces a default billboard with the model', () => {
    expect(apply({ ref3DModel: GLB }, { billboard: { image: 'pin' } }).options.billboard).toBeUndefined();
  });

  it('draws the icon in place of the point, on the ground', () => {
    const { kind, options } = apply({ icon2d: 'icon:sun' }, { point: {} });
    expect(kind).toBe('icon');
    expect(options.billboard).toMatchObject({ heightReference: 'clamp', verticalOrigin: 'bottom' });
    expect(options.point).toBeUndefined();
    expect(options.model).toBeUndefined();
  });

  it('lifts the label above the icon', () => {
    const { options } = apply({ icon2d: 'icon:sun' }, { label: { text: 'A' } }, { iconSize: 48 });
    expect(options.label.pixelOffset.y).toBe(-56);
  });

  it('leaves the default marker alone when nothing was picked', () => {
    const { kind, options } = apply({}, { point: { pixelSize: 9 } });
    expect(kind).toBe('none');
    expect(options).toEqual({ point: { pixelSize: 9 } });
  });

  it('uses the fallback icon only when nothing was picked', () => {
    expect(apply({}, {}, { fallbackIcon: 'icon:trees' }).kind).toBe('icon');
    expect(apply({ ref3DModel: GLB }, {}, { fallbackIcon: 'icon:trees' }).kind).toBe('model');
  });

  it('lets the caller set the rotation (solar trackers follow their axis)', () => {
    const { options } = apply({ ref3DModel: GLB, modelRotation: [10, 0, 0] }, {}, { rotation: [180, 0, 0] });
    expect(options.orientation.hpr.heading).toBeCloseTo(Math.PI);
  });
});
