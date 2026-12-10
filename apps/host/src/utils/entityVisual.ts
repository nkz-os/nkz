/**
 * What the map draws for an entity: the 3D model the user assigned, else the icon they picked, else
 * nothing, and the caller keeps its own marker. One reader for every kind of entity on the map.
 */
import { getIconDataUri } from './mapIcons';
import { rotationOf } from './modelRotation';
import { normalizeAssetUrl } from './urlNormalizer';
import type { EntityVisualAttributes } from '@/types';

/* eslint-disable @typescript-eslint/no-explicit-any */
export type EntityVisual =
  /** rotation: [heading, pitch, roll] in degrees, as the wizard previews it. */
  | { kind: 'model'; url: string; scale: number; rotation: [number, number, number] }
  | { kind: 'icon'; image: string }
  | { kind: 'none' };

const VISUAL_ATTRIBUTES = ['ref3DModel', 'modelScale', 'modelRotation', 'icon2d', 'icon'] as const;

/** The attributes the map draws an entity with, for the lists that rebuild their entities. */
export function pickVisual(entity: any): EntityVisualAttributes {
  return Object.fromEntries(
    VISUAL_ATTRIBUTES.filter((key) => entity?.[key] !== undefined).map((key) => [key, entity[key]]),
  );
}

/** Attribute value, read normalized ({ value }) or as keyValues. */
function plain(attr: any): unknown {
  return attr && typeof attr === 'object' && !Array.isArray(attr) ? attr.value : attr;
}

function firstText(entity: any, keys: string[]): string | undefined {
  for (const key of keys) {
    const value = plain(entity?.[key]);
    if (typeof value === 'string' && value) return value;
  }
  return undefined;
}

export function resolveEntityVisual(entity: any): EntityVisual {
  const model = firstText(entity, ['ref3DModel', 'model3d', 'model3DUrl']);
  if (model) {
    const scale = plain(entity.modelScale);
    return {
      kind: 'model',
      url: normalizeAssetUrl(model),
      scale: typeof scale === 'number' && Number.isFinite(scale) && scale > 0 ? scale : 1,
      rotation: rotationOf(plain(entity.modelRotation)),
    };
  }
  // Robot provisioning stores the picked icon as `icon`.
  const icon = firstText(entity, ['icon2d', 'icon']);
  const image = icon ? getIconDataUri(icon) : null;
  return image ? { kind: 'icon', image: normalizeAssetUrl(image) } : { kind: 'none' };
}

export interface EntityVisualOptions {
  position: any;
  heightReference: any;
  /** Smallest on-screen size of a model, in pixels. */
  minimumPixelSize?: number;
  /** Icon side, in pixels. */
  iconSize?: number;
  /** Icon drawn when the entity has neither model nor icon (`icon:<key>`). */
  fallbackIcon?: string;
  /** Overrides the stored rotation. */
  rotation?: [number, number, number];
}

/**
 * Put the entity's model or icon into its Cesium options. A model leaves `point` (it carries the
 * status colour); an icon takes its place. Returns what was drawn.
 */
export function applyEntityVisual(
  Cesium: any,
  options: Record<string, any>,
  entity: any,
  opts: EntityVisualOptions,
): EntityVisual['kind'] {
  let visual = resolveEntityVisual(entity);
  if (visual.kind === 'none' && opts.fallbackIcon) {
    const image = getIconDataUri(opts.fallbackIcon);
    if (image) visual = { kind: 'icon', image };
  }
  if (visual.kind === 'model') {
    const [heading, pitch, roll] = opts.rotation ?? visual.rotation;
    options.position = opts.position;
    options.orientation = Cesium.Transforms.headingPitchRollQuaternion(
      opts.position,
      new Cesium.HeadingPitchRoll(
        Cesium.Math.toRadians(heading),
        Cesium.Math.toRadians(pitch),
        Cesium.Math.toRadians(roll),
      ),
    );
    options.model = {
      uri: visual.url,
      scale: visual.scale,
      minimumPixelSize: opts.minimumPixelSize ?? 64,
      maximumScale: 20000,
      heightReference: opts.heightReference,
    };
    delete options.billboard;
  } else if (visual.kind === 'icon') {
    const size = opts.iconSize ?? 32;
    options.position = opts.position;
    options.billboard = {
      image: visual.image,
      width: size,
      height: size,
      heightReference: opts.heightReference,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
      verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
    };
    // The label sits above the icon, not over it.
    if (options.label) options.label.pixelOffset = new Cesium.Cartesian2(0, -(size + 8));
    delete options.point;
  }
  return visual.kind;
}
