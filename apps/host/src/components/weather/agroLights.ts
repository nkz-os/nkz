import type { AgroStatusResponse } from '@/services/api';
import { decimalText } from '@/utils/format';
import { isStale } from '@/services/weatherReads';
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
  ['old_reading', 'old_reading'],
  ['no_wind', 'no_wind'],
  ['no_temperature_humidity', 'no_temperature_humidity'],
  ['no_rain', 'no_rain'],
  ['no_rain_forecast', 'no_rain_forecast'],
  ['no_inversion_data', 'no_inversion_data'],
  ['incomplete_days', 'incomplete_days'],
  ['no_soil_moisture', 'no_soil_moisture'],
  ['soil_thresholds_missing', 'no_soil_limits'],
  ['invalid_thresholds', 'no_soil_limits'],
]);

/**
 * The judgement of the service for one light, `unknown` when there is none.
 * An older service takes a missing wind as calm and calls the spraying good:
 * without a wind, only a "do not treat" holds.
 */
export function judgement(name: LightName, status: AgroStatusResponse | null): string {
  const value = status?.semaphores[name] ?? 'unknown';
  if (name === 'spraying' && value !== 'not_suitable' && status?.metrics?.wind_speed == null) return 'unknown';
  return value;
}

/** Modules known not to be active: then waiting brings nothing. Never one whose state could not be told. */
export interface MissingModules {
  weather?: boolean;
  soil?: boolean;
}

/** Text key of a light the service left `unknown`. */
export function unknownTextKey(name: LightName, status: AgroStatusResponse | null, missing: MissingModules = {}): string {
  const reason = (status?.metrics as Record<string, unknown> | null | undefined)?.[`${name}_reason`];
  const known = typeof reason === 'string' ? REASONS.get(reason) : undefined;
  // The soil is judged on its own limits and sensors, before the weather.
  if (name === 'workability' && !known && [status?.soil_status, status?.sensors_status].includes('unavailable')) return `${TEXTS}soil_not_read`;
  // The water balance is made of the closed days; the other two, of the current weather.
  const parts = name === 'irrigation' ? [status?.weather_status, status?.closed_days_status] : [status?.weather_status];
  if (parts.includes('unavailable')) return `${TEXTS}weather_not_read`;
  // Without the soil data of the parcel, the weather alone never gives this one.
  if (name === 'workability' && missing.soil && status && status.soil_status !== 'ok'
    && (known === 'no_soil_limits' || parts.includes('no_data'))) return `${TEXTS}no_soil_module`;
  const waiting = parts.includes('no_data') || known === 'incomplete_days';
  if (waiting && missing.weather) return 'activate_module.weather.title';
  if (waiting) return `${TEXTS}${name === 'irrigation' ? 'incomplete_days' : 'no_data_yet'}`;
  if (name === 'spraying' && status && status.semaphores.spraying !== 'unknown') return `${TEXTS}no_wind`;
  return `${TEXTS}${known ?? 'not_calculated'}`;
}

/** When the reading behind a status was taken, if it is old enough to say so: for the service, or after two days. */
export function oldReadingAt(status: AgroStatusResponse | null): string | null {
  const at = status?.weather?.observed_at ?? null;
  return at && (status?.metrics?.spraying_reason === 'old_reading' || isStale(status?.weather, Date.now())) ? at : null;
}

/** What could not be read: the weather, or only another source of a status whose weather holds. */
export function failureTextKey(status: AgroStatusResponse | null): string {
  return !status || [status.weather_status, status.closed_days_status].includes('unavailable')
    ? 'weather.unavailable' : 'weather.agro_panel.partly_read';
}

/** Reasons of the service that need no figure beside them. The dry limit is the only one of the two of the delta T that forbids. */
const SPRAYING_REASONS = new Map<string, string>([
  ['inversion_risk', 'inversion_risk'],
  ['delta_t', 'air_too_dry'],
  ['precipitation', 'rained'],
  ['rain_risk', 'rain_risk'],
  ['crop_sensitive', 'crop_sensitive'],
]);

/** What is said beside a spraying judgement: what is behind it, and that gusts were not looked at. */
export function sprayingNotes(status: AgroStatusResponse | null, t: (key: string, values?: Record<string, string>) => string, language: string | undefined): string[] {
  if (judgement('spraying', status) === 'unknown') return [];
  const { spraying_reason: reason, spraying_missing: missing, rain_forecast_mm: mm, spraying_wind_limit_ms: limit, wind_gusts: gusts } = status?.metrics ?? {};
  const notes: string[] = [];
  const plain = reason ? SPRAYING_REASONS.get(reason) : undefined;
  if (plain) notes.push(t(`${TEXTS}${plain}`));
  if (reason === 'wind_gusts' && typeof gusts === 'number') {
    notes.push(t(`${TEXTS}gusts`, { kmh: decimalText(gusts * 3.6, language) }));
  }
  if (reason === 'wind_speed') {
    notes.push(typeof limit === 'number'
      ? t(`${TEXTS}wind_above`, { kmh: decimalText(limit * 3.6, language), ms: decimalText(limit, language) })
      : t(`${TEXTS}too_windy`));
  }
  if (reason === 'rain_forecast') notes.push(t(`${TEXTS}rain_forecast`) + (typeof mm === 'number' ? ` (${decimalText(mm, language)} mm)` : ''));
  if (Array.isArray(missing) && missing.includes('wind_gusts')) notes.push(t(`${TEXTS}no_gusts`));
  return notes;
}

/**
 * What a light of the agronomic panel shows. Only the service judges, for a
 * parcel: without its judgement the light is grey and says why, never a
 * recommendation made here out of partial data.
 */
export function agroLight(name: LightName, read: AgroRead | null, hasParcel: boolean, missing: MissingModules = {}): { color: LightColor; textKey: string } {
  if (!hasParcel) return { color: 'gray', textKey: `${TEXTS}needs_parcel` };
  if (!read) return { color: 'gray', textKey: `${TEXTS}calculating` };
  const status = read.state === 'none' ? null : read.status;
  const value = judgement(name, status);
  const color = JUDGED[name][value];
  // A judgement holds whatever else could not be read.
  if (color) return { color, textKey: `${TEXTS}${name}_${value}` };
  if (read.state === 'failed' && !status) return { color: 'gray', textKey: `${TEXTS}weather_not_read` };
  return { color: 'gray', textKey: unknownTextKey(name, status, missing) };
}
