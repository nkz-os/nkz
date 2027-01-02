import { describe, expect, it } from 'vitest';
import type { AgroStatusResponse } from '@/services/api';
import { agroLight, sprayingNotes, unknownTextKey, type LightName } from '../agroLights';

const status = (over: Record<string, unknown>) =>
  ({ semaphores: { spraying: 'unknown', workability: 'unknown', irrigation: 'unknown' }, metrics: null, ...over }) as unknown as AgroStatusResponse;
const key = (name: LightName, s: AgroStatusResponse, missing = {}) => unknownTextKey(name, s, missing).replace('weather.agro_panel.conditions.', '');
const fresh = status({ weather_status: 'no_data', closed_days_status: 'no_data', soil_status: 'no_data' });
const LIGHTS: LightName[] = ['spraying', 'workability', 'irrigation'];

describe('a parcel that has no calculation yet', () => {
  it('says how often the weather comes, and that the irrigation takes three days', () => {
    expect(LIGHTS.map((l) => key(l, fresh))).toEqual(['no_data_yet', 'no_data_yet', 'incomplete_days']);
    const secondDay = status({ weather_status: 'ok', closed_days_status: 'ok', metrics: { irrigation_reason: 'incomplete_days' } });
    expect(key('irrigation', secondDay)).toBe('incomplete_days');
  });

  it('never says it of a reading that failed', () => {
    for (const closed of ['no_data', 'unavailable']) {
      const failed = status({ weather_status: 'unavailable', closed_days_status: closed, soil_status: 'no_data' });
      for (const l of LIGHTS) expect(key(l, failed, { soil: true, weather: true })).toBe('weather_not_read');
    }
    const soilFailed = status({ weather_status: 'no_data', soil_status: 'unavailable' });
    expect(key('workability', soilFailed, { soil: true })).toBe('soil_not_read');
  });

  it('promises nothing when the module that brings it is not active', () => {
    expect(LIGHTS.map((l) => key(l, fresh, { weather: true })))
      .toEqual(['activate_module.weather.title', 'activate_module.weather.title', 'activate_module.weather.title']);
    expect(key('workability', fresh, { soil: true })).toBe('no_soil_module');
    expect(key('spraying', fresh, { soil: true })).toBe('no_data_yet');
  });

  it('names the soil module as inactive only when the soil data is what is missing', () => {
    const noLimits = status({ weather_status: 'ok', soil_status: 'no_data', metrics: { workability_reason: 'soil_thresholds_missing' } });
    expect(key('workability', noLimits)).toBe('no_soil_limits');
    expect(key('workability', noLimits, { soil: true })).toBe('no_soil_module');
    const noMoisture = status({ weather_status: 'ok', soil_status: 'ok', metrics: { workability_reason: 'no_soil_moisture' } });
    expect(key('workability', noMoisture, { soil: true })).toBe('no_soil_moisture');
    const soilKept = status({ weather_status: 'no_data', soil_status: 'ok' });
    expect(key('workability', soilKept, { soil: true })).toBe('no_data_yet');
  });

  it('a judgement holds whatever module is not active', () => {
    const judged = status({ semaphores: { spraying: 'unknown', workability: 'too_wet', irrigation: 'deficit' } });
    expect(agroLight('workability', { state: 'data', status: judged }, true, { soil: true, weather: true }).color).toBe('red');
  });
});

describe('why not to spray', () => {
  const shown = (k: string, values?: Record<string, string>) => `${k.split('.').pop()} ${Object.values(values ?? {}).join(' ')}`.trim();
  const notes = (spraying: string, metrics: Record<string, unknown>) =>
    sprayingNotes(status({ semaphores: { spraying }, metrics: { wind_speed: 2, ...metrics } }), shown, 'es');

  it('writes the gusts, which come in m/s, in km/h', () => {
    expect(notes('not_suitable', { spraying_reason: 'wind_gusts', wind_gusts: 10 })).toEqual(['gusts 36,0']);
  });

  it('has words for every reason of the service', () => {
    const words = { inversion_risk: 'inversion_risk', delta_t: 'air_too_dry', precipitation: 'rained' };
    for (const [reason, word] of Object.entries(words)) expect(notes('not_suitable', { spraying_reason: reason })).toEqual([word]);
    for (const reason of ['rain_risk', 'crop_sensitive']) expect(notes('caution', { spraying_reason: reason })).toEqual([reason]);
  });
});
