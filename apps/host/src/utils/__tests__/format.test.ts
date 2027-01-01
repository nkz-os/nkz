import { describe, expect, it } from 'vitest';
import { decimalText } from '../format';

describe('a measured value', () => {
  it('takes the decimal mark of the language', () => {
    for (const language of ['es', 'eu', 'fr', 'ca', 'pt', 'es-ES']) expect(decimalText(3.24, language)).toBe('3,2');
    expect(decimalText(3.24, 'en')).toBe('3.2');
    expect(decimalText(3, 'es')).toBe('3,0');
    expect(decimalText(1015.6, 'es', 0)).toBe('1016');
  });

  it('is a gap, not a 0, when it is not a number', () => {
    for (const value of [null, undefined, Number.NaN, '3']) expect(decimalText(value, 'es')).toBe('—');
  });
});
