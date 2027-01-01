import { describe, expect, it } from 'vitest';
import type { AgroStatusResponse } from '@/services/api';
import { sprayingNotes } from '../agroLights';

const shown = (key: string, values?: Record<string, string>) => `${key.split('.').pop()} ${Object.values(values ?? {}).join(' ')}`.trim();
const status = (metrics: Record<string, unknown>) =>
  ({ semaphores: { spraying: 'not_suitable' }, metrics: { wind_speed: 4, ...metrics } }) as unknown as AgroStatusResponse;

describe('the note beside a spraying judgement', () => {
  it('writes the limit of the service in km/h and m/s, with the decimals of the language', () => {
    const windy = status({ spraying_reason: 'wind_speed', spraying_wind_limit_ms: 3 });
    expect(sprayingNotes(windy, shown, 'es')).toEqual(['wind_above 10,8 3,0']);
    expect(sprayingNotes(windy, shown, 'en')).toEqual(['wind_above 10.8 3.0']);
  });

  it('invents no limit when the service sends none, and says nothing of a code it does not know', () => {
    expect(sprayingNotes(status({ spraying_reason: 'wind_speed' }), shown, 'es')).toEqual(['too_windy']);
    expect(sprayingNotes(status({ spraying_reason: 'some_new_code' }), shown, 'es')).toEqual([]);
  });
});
