import { describe, expect, it } from 'vitest';
import { formatReading } from '../formatReading';

describe('formatReading', () => {
  it.each([
    [0.231, '0.231'], [0.04837, '0.0484'], [-0.12, '-0.12'], [7.2345, '7.23'], [9.4, '9.4'], [9.999, '10'],
    [12.28, '12.3'], [15517.49, '15517.5'], [12, '12'], [0, '0'], [1e6, '1000000'],
    ['open', 'open'], [true, 'true'], [NaN, 'NaN'],
  ])('%s -> %s', (value, text) => {
    expect(formatReading(value)).toBe(text);
  });
});
