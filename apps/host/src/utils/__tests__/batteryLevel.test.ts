import { describe, expect, it } from 'vitest';
import { batteryPercent } from '../batteryLevel';

describe('batteryPercent', () => {
  it('reads the SDM fraction as a percentage', () => {
    expect(batteryPercent(0.82)).toBe(82);
    expect(batteryPercent(0.82, 'C62')).toBe(82);
    expect(batteryPercent(1)).toBe(100);
    expect(batteryPercent(0)).toBe(0);
    expect(batteryPercent(0.005)).toBe(1);
  });

  it('keeps a reading that is already a percentage', () => {
    expect(batteryPercent(85, 'P1')).toBe(85);
    expect(batteryPercent(0.5, 'P1')).toBe(1);
    expect(batteryPercent(85, '%')).toBe(85);
    expect(batteryPercent(85)).toBe(85);
  });

  it('gives no value when the level is unknown or out of range', () => {
    expect(batteryPercent(-1)).toBeNull();
    expect(batteryPercent(undefined)).toBeNull();
    expect(batteryPercent(null)).toBeNull();
    expect(batteryPercent(Number.NaN)).toBeNull();
    expect(batteryPercent('0.8')).toBeNull();
    expect(batteryPercent(1.5, 'C62')).toBeNull();
    expect(batteryPercent(140)).toBeNull();
  });
});
