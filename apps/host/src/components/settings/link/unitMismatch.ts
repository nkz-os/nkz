/**
 * The sentence for a unit mismatch (rulings R55): which unit the parameter is measured in and which one the
 * datalogger declares. `expected` is the parameter's unit of record, else its unit code; nothing is converted.
 */
import { LINK_KEY } from './linkText';
import type { Parameter } from './outputRows';

export type MismatchFamily = 'place.problem' | 'assigned_problem';

export interface MismatchText {
  key: string;
  params: Record<string, string>;
}

const known = (value: string | null | undefined): string | null => {
  const text = typeof value === 'string' ? value.trim() : '';
  return text === '' ? null : text;
};

export function unitMismatchText(
  family: MismatchFamily,
  parameter: string,
  declaredUnit: string | null,
  parameters: Parameter[],
): MismatchText {
  const entry = parameters.find((p) => p.sdmAttribute === parameter);
  const expected = known(entry?.unit) ?? known(entry?.unitCode);
  const declared = known(declaredUnit);
  const base = `${LINK_KEY}.${family}.unit_mismatch`;
  if (expected === null) return { key: `${base}_generic`, params: { parameter } };
  if (declared === null) return { key: `${base}_no_declared`, params: { parameter, expected } };
  return { key: base, params: { parameter, expected, declared } };
}
