import { ageBand, measurementsByDevice } from '../deviceMeasurement';
import { describe, expect, it } from 'vitest';
import { deviceReadings, formatValue, readingAge, unitSymbol } from '../deviceMeasurement';

const p = (value: unknown, extra = {}) => ({ type: 'Property', value, ...extra });
const AT = '2026-12-11T12:20:00.000Z';
const legacy = (channel: string, magnitude: string, value: unknown, unitCode?: string, at = AT) => ({
  id: `urn:ngsi-ld:DeviceMeasurement:acme:d1:${channel}`, type: 'DeviceMeasurement',
  controlledProperty: p(channel), measurementType: p(magnitude), numValue: p(value, unitCode ? { unitCode } : {}), dateObserved: p(at),
});
const sdm = (channel: string, property: string, statistic: string, value: number) => ({
  ...legacy(property, statistic, value, 'CEL'), name: p(channel),
});
const channels = (es: unknown[]) => deviceReadings(es).map((r) => r.channel);

describe('deviceReadings', () => {
  it('one reading per magnitude, with its own unit and time', () => {
    expect(deviceReadings([
      legacy('airTemperature', 'airTemperature', 14.0667, 'CEL'),
      legacy('airTemperatureMin', 'airTemperature', 14, 'CEL'),
      legacy('airTemperatureMax', 'airTemperature', 14.1, 'CEL'),
      legacy('airTemperatureStdDev', 'airTemperature', 0.04, 'CEL'),
    ])).toEqual([{ channel: 'airTemperature', value: 14.0667, unit: '°C', observedAt: AT, low: 'airTemperatureMin', high: 'airTemperatureMax' }]);
  });

  it('reads the SDM shape the same way', () => {
    expect(channels([sdm('soilTemperature', 'soilTemperature', 'mean', 9), sdm('soilTemperatureMin', 'soilTemperature', 'min', 8),
      sdm('soilTemperatureStdDev', 'soilTemperature', 'stddev', 0)])).toEqual(['soilTemperature']);
  });

  it('a name with an unknown measurementType is still the channel (flag rolled back)', () => {
    expect(channels([{ ...legacy('airTemperature', 'airTemperature', 1), name: p('airTemperatureMin') }])).toEqual(['airTemperatureMin']);
  });

  it('shows a magnitude nobody foresaw, and a statistic that is all there is', () => {
    expect(channels([legacy('somethingNew', 'somethingNew', 3), legacy('windSpeedMax', 'windSpeed', 9)])).toEqual(['somethingNew', 'windSpeedMax']);
  });

  it('keeps apart channels of the same property', () => {
    expect(channels([sdm('t10', 'soilTemperature', 'mean', 9), sdm('t30', 'soilTemperature', 'mean', 8)])).toEqual(['t10', 't30']);
  });

  it('zero and text are readings; no value is not', () => {
    const { numValue: _n, ...noNum } = legacy('state', 'state', 0);
    expect(deviceReadings([legacy('rain', 'rain', 0, 'MMT'), { ...noNum, textValue: p('open') }, legacy('x', 'x', null), {}, null, 'y'])
      .map((r) => [r.channel, r.value, r.unit])).toEqual([['rain', 0, 'mm'], ['state', 'open', null]]);
  });

  it('keeps the newest of a channel that comes twice', () => {
    const old = legacy('rain', 'rain', 1, undefined, '2026-12-10T00:00:00Z');
    expect(deviceReadings([legacy('rain', 'rain', 2), old])[0].value).toBe(2);
    expect(deviceReadings([old, legacy('rain', 'rain', 2)])[0].value).toBe(2);
  });

  it('accepts the stored IRIs', () => {
    const iri = (k: string) => `https://smartdatamodels.org/dataModel.Device/${k}`;
    expect(deviceReadings([{ [iri('controlledProperty')]: p('rain'), [iri('numValue')]: p(4, { unitCode: 'MMT' }), 'https://smartdatamodels.org/dateObserved': p(AT) }]))
      .toEqual([{ channel: 'rain', value: 4, unit: 'mm', observedAt: AT }]);
  });
});

describe('units, values and ages', () => {
  it('prints no unit for C62 or none, and an unknown code as it comes', () => {
    expect(['C62', undefined, '', 'D54', 'ZZZ'].map(unitSymbol)).toEqual([null, null, null, 'W/m²', 'ZZZ']);
  });

  it('writes numbers in the language', () => {
    expect([formatValue(14.0667, 'es'), formatValue(14.0667, 'eu'), formatValue(0.0479, 'en'), formatValue('open', 'es')]).toEqual(['14,1', '14,1', '0.0479', 'open']);
  });

  it('counts the age from the reading', () => {
    const now = Date.parse(AT);
    const ago = (min: number) => { const a = readingAge(new Date(now - min * 60_000).toISOString(), now); return `${a?.n} ${a?.key}`; };
    expect([ago(2), ago(59), ago(61), ago(47 * 60), ago(72 * 60), ago(0), ago(-5)])
      .toEqual(['2 minutes', '59 minutes', '1 hours', '47 hours', '3 days', '0 now', '0 now']);
    expect([readingAge(null, now), readingAge('nope', now)]).toEqual([null, null]);
  });
});

describe('ageBand', () => {
  it.each([[0, 'live'], [14, 'live'], [15, 'late'], [61, 'late'], [179, 'late'], [180, 'old']])('%i min is %s', (min, band) => {
    expect(ageBand(new Date(1e12 - min * 60_000).toISOString(), 1e12)).toBe(band);
  });
  it('no time is old', () => { expect(ageBand(null, 1e12)).toBe('old'); });
});

describe('measurementsByDevice', () => {
  const IRI = 'https://smartdatamodels.org/dataModel.Device/';
  it.each(['refDevice', 'hasDevice', `${IRI}hasDevice`, `${IRI}refDevice`])('reads the link as %s', (key) => {
    const es = [{ [key]: { type: 'Relationship', object: 'd' } }, { [key]: 'd' }];
    expect(measurementsByDevice(es)).toEqual(new Map([['d', es]]));
  });

  it('leaves out what belongs to no sensor', () => {
    expect(measurementsByDevice([{}, null, { refDevice: {} }]).size).toBe(0);
  });
});
