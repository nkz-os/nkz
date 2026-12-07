/**
 * Solar tracker orientation (contract rule). A tracker stores `axisAzimuth`
 * (degrees clockwise from north); the signed angle is a live value that never
 * lives on the entity. Engines take tilt + facing azimuth:
 *   tilt = |angle|; facing = axis + 90 when angle < 0, else axis - 90 (mod 360).
 */

/* eslint-disable @typescript-eslint/no-explicit-any */
const AXIS_AZIMUTH_IRI = 'https://nkz-os.org/ns/axisAzimuth';

const mod360 = (deg: number) => ((deg % 360) + 360) % 360;

/** Facing azimuth (deg from north) of the panel for a signed angle on a tracker axis. */
export function panelFacingAzimuth(axisAzimuth: number, angle: number): number {
  return mod360(angle < 0 ? axisAzimuth + 90 : axisAzimuth - 90);
}

/** Panel tilt (deg from horizontal) for a signed angle. */
export function panelTilt(angle: number): number {
  return Math.abs(angle);
}

/** `axisAzimuth` of a SolarTracker entity (short name, full IRI, NGSI-LD or plain); null when absent. */
export function readAxisAzimuth(entity: any): number | null {
  const raw = entity?.axisAzimuth ?? entity?.[AXIS_AZIMUTH_IRI];
  const value = raw && typeof raw === 'object' ? raw.value : raw;
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/**
 * Model [heading, pitch, roll] in degrees for a SolarTracker. There is no stored
 * angle, so the panel is drawn horizontal with its heading along the axis.
 */
export function solarTrackerModelRotation(entity: any): [number, number, number] {
  return [mod360(readAxisAzimuth(entity) ?? 0), 0, 0];
}
