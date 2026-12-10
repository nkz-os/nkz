/** Locale key prefix of the datalogger link texts. */
export const LINK_KEY = 'dataloggers.link';

/** Server enumerations are closed sets (one locale key per value); any other value takes `unknown`. */
export const DECLARATION_REASONS = ['invalid', 'too_large', 'too_many_sensors', 'too_many_outputs'] as const;
export const REJECTION_REASONS = [
  'malformed',
  'duplicate_output',
  'unknown_id',
  'bad_external_id',
  'omits_published',
  'cutover_mismatch',
] as const;
export const ASSIGNED_PROBLEMS = ['unit_unknown', 'unit_mismatch'] as const;

/** `dataloggers.link.<family>.<value>`, or `.unknown` when the value is not one of `known`. */
export function enumKey(family: string, value: string | null | undefined, known: readonly string[]): string {
  return `${LINK_KEY}.${family}.${value && known.includes(value) ? value : 'unknown'}`;
}

/** `place.problem.*`: the output problems the server can name (api-as-built 2.3). */
export const PLACE_PROBLEMS = [
  'duplicate_name',
  'unit_unknown',
  'no_parameter',
  'unit_mismatch',
  'undeclared',
  'duplicate_output',
  'duplicate_parameter',
  'statistics_invalid',
] as const;
