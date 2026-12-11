import { describe, expect, it } from 'vitest';
import { mediumBody, mediumIsComplete, resolveMedium, savedMedium, unusualMedia } from './medium';

const P = (sdmAttribute: string, defaultMedium?: string | null) => ({ sdmAttribute, unitCode: null, defaultMedium });
const PARAMS = [P('airTemperature', 'ambientAir'), P('relativeHumidity', 'ambientAir'), P('soilMoisture', 'soil'),
  P('stemDiameter', 'plant'), P('windSpeed', null), P('odd', 'somewhere')];
const none = { outputs: {} };

describe('resolveMedium', () => {
  it('proposes the medium of the parameters', () => {
    expect(resolveMedium(['stemDiameter'], PARAMS, none)).toEqual({ sensor: { medium: 'plant' }, outputs: {} });
  });
  it('proposes another medium for the outputs that measure another', () => {
    expect(resolveMedium(['airTemperature', 'relativeHumidity', 'soilMoisture'], PARAMS, none)).toEqual({
      sensor: { medium: 'ambientAir' }, outputs: { soilMoisture: { medium: 'soil' } },
    });
  });
  it.each([[['windSpeed']], [['airTemperature', 'windSpeed']], [['odd']], [[]]])('asks when a parameter has no usual medium: %j', (attributes) => {
    expect(resolveMedium(attributes as string[], PARAMS, none).sensor).toBeUndefined();
  });
  it('a chosen medium replaces the proposal for every output that followed it', () => {
    const sensor = { medium: 'ambientAirUnderStructure' as const, structure: 'urn:ngsi-ld:AgriSolarPark:acme:p1' };
    expect(resolveMedium(['airTemperature', 'relativeHumidity', 'soilMoisture'], PARAMS, { sensor, outputs: {} })).toEqual({
      sensor, outputs: { soilMoisture: { medium: 'soil' } },
    });
  });
  it('keeps what was chosen for an output and drops it when the output is not published', () => {
    const choice = { outputs: { soilMoisture: 'same' as const, airTemperature: { medium: 'equipment' as const } } };
    expect(resolveMedium(['airTemperature', 'soilMoisture'], PARAMS, choice).outputs).toEqual({ airTemperature: { medium: 'equipment' } });
    expect(resolveMedium(['soilMoisture'], PARAMS, choice).outputs).toEqual({});
  });
  it('an older server proposes nothing', () => {
    expect(resolveMedium(['airTemperature'], [{ sdmAttribute: 'airTemperature', unitCode: null }], none).sensor).toBeUndefined();
  });
});

describe('mediumIsComplete', () => {
  it('needs the sensor medium and every required field', () => {
    expect(mediumIsComplete({ outputs: {} })).toBe(false);
    expect(mediumIsComplete({ sensor: { medium: 'plant' }, outputs: {} })).toBe(false);
    expect(mediumIsComplete({ sensor: { medium: 'plant', organ: 'stem' }, outputs: {} })).toBe(true);
    expect(mediumIsComplete({ sensor: { medium: 'ambientAir' }, outputs: { soilMoisture: { medium: 'soil' } } })).toBe(false);
  });
});

it('mediumBody sends the sensor medium and the outputs that differ', () => {
  expect(mediumBody({ sensor: { medium: 'ambientAir' }, outputs: { soilMoisture: { medium: 'soil', depthFrom: 0, depthTo: 10 } } })).toEqual({
    observationContext: { medium: 'ambientAir' },
    channelOverrides: { soilMoisture: { observationContext: { medium: 'soil', depthFrom: 0, depthTo: 10 } } },
  });
});

describe('a placed sensor', () => {
  const saved = { observationContext: { medium: 'ambientAirUnderStructure' }, channelOverrides: { soilMoisture: { observationContext: { medium: 'soil' } } } };
  it('reads the medium of an output, else the sensor one, else none', () => {
    expect(savedMedium(saved, 'soilMoisture')).toBe('soil');
    expect(savedMedium(saved, 'airTemperature')).toBe('ambientAirUnderStructure');
    expect(savedMedium({ observationContext: {}, channelOverrides: {} })).toBeNull();
  });
  it('points out a parameter measured elsewhere, any air counting as air', () => {
    expect(unusualMedia(saved, ['airTemperature', 'soilMoisture', 'stemDiameter', 'windSpeed'], PARAMS)).toEqual(['stemDiameter']);
  });
});
