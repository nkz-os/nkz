/** The forecast names the right day east and west of UTC (CI itself runs in UTC, where the error does not show). */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { WeatherWidget } from '../WeatherWidget';
import { forecastDay } from '@/utils/dailyForecast';

const get = vi.hoisted(() => vi.fn());
vi.mock('@/services/api', () => ({
  default: {
    get: (...args: unknown[]) => get(...args),
    listParcels: () => Promise.resolve([{ id: 'urn:ngsi-ld:AgriParcel:acme:p1', name: 'North' }]),
    getWeatherAlerts: () => Promise.resolve({ alerts: [], count: 0 }),
  },
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key, language: 'en' }) }));

const zone = process.env.TZ;
afterEach(() => { vi.useRealTimers(); process.env.TZ = zone; });

describe('the day of a forecast', () => {
  it.each(['Europe/Madrid', 'Atlantic/Azores', 'America/Bogota', 'UTC'])('starts today with the data of today in %s', async (tz) => {
    process.env.TZ = tz;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date('2027-01-02T12:00:00Z'));
    const day = (date: string, temp: number) => ({ observed_at: date, temp_avg: temp, temp_max: temp, temp_min: temp });
    get.mockImplementation((url: string) => Promise.resolve({
      data: url.includes('/parcel/') ? { observations: [day('2027-01-02', 11), day('2027-01-03', 22)] } : {},
    }));
    render(<WeatherWidget />);
    const today = await screen.findByText(/^(2 Sat|Sat,? 2)$/);
    expect(today.parentElement?.textContent).toContain('11°');
    expect(screen.getByText(/^(3 Sun|Sun,? 3)$/).parentElement?.textContent).toContain('22°');
  });

  it('is the local day of a moment, and nothing for what is not a date', () => {
    process.env.TZ = 'Europe/Madrid';
    expect(forecastDay('2027-01-02T23:30:00Z')).toBe('2027-01-03');
    expect(forecastDay('soon')).toBeNull();
    expect(forecastDay(null)).toBeNull();
  });

  it('tells the two forms the service writes apart: a day of a parcel, and the moment of a station', () => {
    process.env.TZ = 'Atlantic/Azores';
    expect(forecastDay('2027-01-02')).toBe('2027-01-02');
    expect(forecastDay('2027-01-02T00:30:00+00:00')).toBe('2027-01-01');
  });
});
