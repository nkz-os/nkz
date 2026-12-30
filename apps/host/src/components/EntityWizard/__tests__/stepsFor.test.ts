import { describe, expect, it } from 'vitest';
import { stepsFor } from '../stepsFor';

const ids = (category: Parameters<typeof stepsFor>[0], type: string | null) => stepsFor(category, type).map((s) => s.id);

describe('stepsFor', () => {
  it('a parcel has no visual step', () => {
    expect(ids('assets', 'AgriParcel')).toEqual(['type', 'geo-config', 'geometry', 'summary']);
  });

  it('other fixed assets and the fleet keep it', () => {
    expect(ids('assets', 'Building')).toContain('visualization');
    expect(ids('fleet', 'AgriculturalRobot')).toContain('visualization');
  });

  it('only a Device has the datalogger step', () => {
    expect(ids('sensors', 'Device')).toContain('datalogger');
    expect(ids('sensors', 'WeatherObserved')).not.toContain('datalogger');
  });
});
