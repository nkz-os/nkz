import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { dailyForecast } from '@/utils/dailyForecast';

const zone = process.env.TZ;
const now = new Date('2027-01-01T12:00:00Z');

beforeEach(() => { process.env.TZ = 'Europe/Madrid'; });
afterEach(() => { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; });

describe('the days of a forecast', () => {
  it('carry the rain probability of the service, never one worked out from the millimetres', () => {
    expect(dailyForecast([{ observed_at: '2027-01-01', precip_mm: 3, precip_probability: 94 }], now)[0])
      .toMatchObject({ rainProbability: 94, rainMm: 3 });
    expect(dailyForecast([{ observed_at: '2027-01-01', precip_mm: 3 }], now)[0])
      .toMatchObject({ rainProbability: null, rainMm: 3 });
  });

  it('tell no data from zero', () => {
    expect(dailyForecast([{ observed_at: '2027-01-01', temp_max: null }], now)).toEqual([
      { day: '2027-01-01', maxC: null, minC: null, rainProbability: null, rainMm: null }]);
    expect(dailyForecast([{ observed_at: '2027-01-01', temp_min: 0, temp_max: 0, precip_mm: 0, precip_probability: 0 }], now))
      .toEqual([{ day: '2027-01-01', maxC: 0, minC: 0, rainProbability: 0, rainMm: 0 }]);
  });

  it('start today, in order, five at most, and leave out a row without a date', () => {
    const rows = ['2027-01-07', '2026-12-31', '2027-01-03', '2027-01-01', null, '2027-01-02', '2027-01-04', '2027-01-05']
      .map((observed_at) => ({ observed_at }));
    expect(dailyForecast(rows, now).map(({ day }) => day))
      .toEqual(['2027-01-01', '2027-01-02', '2027-01-03', '2027-01-04', '2027-01-05']);
  });

  it('start on the local day, already tomorrow in Madrid at half past eleven at night UTC', () => {
    expect(dailyForecast([{ observed_at: '2027-01-01' }, { observed_at: '2027-01-02' }], new Date('2027-01-01T23:30:00Z'))
      .map(({ day }) => day)).toEqual(['2027-01-02']);
  });
});
