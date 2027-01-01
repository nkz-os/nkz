import { describe, expect, it } from 'vitest';
import { figureName, isComputedSource, isComputedStation } from '../weatherNames';

const texts: Record<string, string> = {
  'weather.wind': 'Vent', 'weather.agro_panel.wind': 'Vent :', 'weather.wind_forecast_23h': 'Vent prévu (23 h)',
};
const t = (key: string) => texts[key] ?? key;

describe('names of the weather figures', () => {
  it('keeps the colon of the name it replaces', () => {
    expect(figureName(t, 'wind', true)).toBe('Vent prévu (23 h)');
    expect(figureName(t, 'wind', true, 'weather.agro_panel.wind')).toBe('Vent prévu (23 h) :');
    expect(figureName(t, 'wind', false, 'weather.agro_panel.wind')).toBe('Vent :');
  });

  it('calls computed only what is known to be', () => {
    expect(['OPEN-METEO', 'WEATHER-OBS', 'WEATHER-MAP'].every(isComputedSource)).toBe(true);
    expect(['SENSOR_REAL', undefined, null, ''].some(isComputedSource)).toBe(false);
    expect(isComputedStation('urn:ngsi-ld:WeatherObserved:acme:parcel-p1')).toBe(true);
    expect([undefined, 'urn:ngsi-ld:WeatherObserved:acme:w1', 'urn:ngsi-ld:Device:acme:parcel-p1'].some(isComputedStation)).toBe(false);
  });
});
