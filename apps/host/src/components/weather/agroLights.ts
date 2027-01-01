import type { AgroStatusResponse } from '@/services/api';
import type { AgroRead } from '@/services/agroStatusReads';

export type LightName = 'spraying' | 'workability' | 'irrigation';
export type LightColor = 'green' | 'yellow' | 'red' | 'gray';

const TEXTS = 'weather.agro_panel.conditions.';

const JUDGED: Record<LightName, Record<string, LightColor>> = {
  spraying: { optimal: 'green', caution: 'yellow', not_suitable: 'red' },
  workability: { optimal: 'green', caution: 'yellow', too_wet: 'red', too_dry: 'red' },
  irrigation: { satisfied: 'green', alert: 'yellow', deficit: 'red' },
};

/** Why the service did not judge. A code that is not here gets the general text, never the code itself. */
const REASONS = new Map<string, string>([
  ['no_wind', 'no_wind'],
  ['no_temperature_humidity', 'no_temperature_humidity'],
  ['no_rain', 'no_rain'],
  ['incomplete_days', 'incomplete_days'],
  ['no_soil_moisture', 'no_soil_moisture'],
  ['soil_thresholds_missing', 'no_soil_limits'],
  ['invalid_thresholds', 'no_soil_limits'],
]);

/** Text key of a light the service left `unknown`. */
export function unknownTextKey(name: LightName, status: AgroStatusResponse | null): string {
  // The water balance is made of the closed days; the other two, of the current weather.
  const parts = name === 'irrigation' ? [status?.weather_status, status?.closed_days_status] : [status?.weather_status];
  if (parts.includes('unavailable')) return `${TEXTS}weather_not_read`;
  if (parts.includes('no_data')) return `${TEXTS}no_data_yet`;
  const reason = (status?.metrics as Record<string, unknown> | null | undefined)?.[`${name}_reason`];
  return `${TEXTS}${(typeof reason === 'string' && REASONS.get(reason)) || 'not_calculated'}`;
}

/** Spraying can be judged without gusts; then it is said that they were not looked at. */
export function judgedWithoutGusts(status: AgroStatusResponse | null): boolean {
  const missing = status?.metrics?.spraying_missing;
  return status?.semaphores.spraying !== 'unknown' && Array.isArray(missing) && missing.includes('wind_gusts');
}

/**
 * What a light of the agronomic panel shows. Only the service judges, for a
 * parcel: without its judgement the light is grey and says why, never a
 * recommendation made here out of partial data.
 */
export function agroLight(name: LightName, read: AgroRead | null, hasParcel: boolean): { color: LightColor; textKey: string } {
  if (!hasParcel) return { color: 'gray', textKey: `${TEXTS}needs_parcel` };
  if (!read) return { color: 'gray', textKey: `${TEXTS}calculating` };
  const status = read.state === 'none' ? null : read.status;
  const value = status?.semaphores[name];
  const color = value && JUDGED[name][value];
  // A judgement holds whatever else could not be read.
  if (color) return { color, textKey: `${TEXTS}${name}_${value}` };
  if (read.state === 'failed' && !status) return { color: 'gray', textKey: `${TEXTS}weather_not_read` };
  return { color: 'gray', textKey: unknownTextKey(name, status) };
}
