import { describe, expect, it } from 'vitest';
import { labelStackIndex } from '../labelStack';

describe('labelStackIndex', () => {
  it('gives each label at the same point its own place, in order', () => {
    const index = labelStackIndex([
      { id: 'a', lng: -2, lat: 42 }, { id: 'b', lng: -2, lat: 42 }, { id: 'c', lng: -2, lat: 42 },
    ]);
    expect([index.get('a'), index.get('b'), index.get('c')]).toEqual([0, 1, 2]);
  });

  it('leaves labels at different points where they were', () => {
    const index = labelStackIndex([{ id: 'a', lng: -2, lat: 42 }, { id: 'b', lng: -2.001, lat: 42 }]);
    expect([index.get('a'), index.get('b')]).toEqual([0, 0]);
  });

  it('treats points a few centimetres apart as the same point', () => {
    const index = labelStackIndex([{ id: 'a', lng: -2, lat: 42 }, { id: 'b', lng: -2.000001, lat: 42.000001 }]);
    expect(index.get('b')).toBe(1);
  });
});
