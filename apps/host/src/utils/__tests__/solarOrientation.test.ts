import { describe, expect, it } from 'vitest';
import { panelFacingAzimuth, panelTilt, readAxisAzimuth, solarTrackerModelRotation } from '../solarOrientation';

describe('panelFacingAzimuth (contract table)', () => {
  it('axis 90: -55 faces south, +55 faces north', () => {
    expect(panelFacingAzimuth(90, -55)).toBe(180);
    expect(panelFacingAzimuth(90, 55)).toBe(0);
  });
  it('axis 0: -55 faces east, +55 faces west', () => {
    expect(panelFacingAzimuth(0, -55)).toBe(90);
    expect(panelFacingAzimuth(0, 55)).toBe(270);
  });
  it('wraps into 0-360', () => {
    expect(panelFacingAzimuth(300, -10)).toBe(30);
    expect(panelFacingAzimuth(10, 10)).toBe(280);
  });
  it('tilt is the absolute angle', () => {
    expect(panelTilt(-55)).toBe(55);
    expect(panelTilt(30)).toBe(30);
  });
});

describe('solarTrackerModelRotation', () => {
  it('draws horizontal with heading from axisAzimuth (NGSI-LD, plain and full IRI)', () => {
    expect(solarTrackerModelRotation({ axisAzimuth: { type: 'Property', value: 90 } })).toEqual([90, 0, 0]);
    expect(solarTrackerModelRotation({ axisAzimuth: 0 })).toEqual([0, 0, 0]);
    expect(solarTrackerModelRotation({ 'https://nkz-os.org/ns/axisAzimuth': { value: 450 } })).toEqual([90, 0, 0]);
  });
  it('falls back to heading 0 without axisAzimuth and never invents a tilt', () => {
    expect(solarTrackerModelRotation({})).toEqual([0, 0, 0]);
    expect(readAxisAzimuth({ axisAzimuth: { value: 'x' } })).toBeNull();
  });
});
