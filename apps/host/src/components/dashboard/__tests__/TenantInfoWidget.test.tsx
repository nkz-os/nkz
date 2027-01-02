/** The dashboard header repeats the weather card's reading: it never asks for its own and never makes a value up. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const { apiGet } = vi.hoisted(() => ({ apiGet: vi.fn(() => Promise.resolve({ data: { observations: [{}] } })) }));
vi.mock('@/services/api', () => ({ default: { get: apiGet } }));
const session = vi.hoisted(() => ({ roles: undefined as string[] | undefined, language: 'en' }));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ user: { name: 'Ane', roles: session.roles }, tenantName: 'demo-coop' }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key, language: session.language }) }));

import { TenantInfoWidget } from '../TenantInfoWidget';
import type { CurrentConditions } from '@/components/WeatherWidget';

const conditions = (extra: Partial<CurrentConditions>): CurrentConditions =>
  ({ state: 'ready', tempC: null, windKmh: null, precipMm: null, ...extra });

describe('TenantInfoWidget weather', () => {
  it('writes the decimals as the language does, like the weather card', () => {
    session.language = 'es';
    render(<TenantInfoWidget weather={conditions({ tempC: 7.4 })} onRetryWeather={vi.fn()} />);
    session.language = 'en';
    expect(screen.getByText('7,4°C')).toBeTruthy();
  });

  it('shows the reading it is given', () => {
    render(<TenantInfoWidget weather={conditions({ tempC: 23.6, windKmh: 12 })} onRetryWeather={vi.fn()} />);
    expect(screen.getByText('23.6°C')).toBeTruthy();
    expect(screen.getByText(/12 dashboard\.tenant_info\.wind_unit/)).toBeTruthy();
    expect(apiGet).not.toHaveBeenCalled();
  });

  it('shows calm wind and zero degrees as values', () => {
    render(<TenantInfoWidget weather={conditions({ tempC: 0, windKmh: 0 })} onRetryWeather={vi.fn()} />);
    expect(screen.getByText('0.0°C')).toBeTruthy();
    expect(screen.getByText(/^0 dashboard\.tenant_info\.wind_unit/)).toBeTruthy();
  });

  it('shows a dash for a value the observation does not carry, never a made-up one', async () => {
    render(<TenantInfoWidget weather={conditions({})} onRetryWeather={vi.fn()} />);
    await waitFor(() => expect(screen.getAllByText('—')).toHaveLength(2));
    expect(screen.queryByText(/°C/)).toBeNull();
    expect(screen.queryByText(/dashboard\.tenant_info\.wind_unit/)).toBeNull();
    expect(screen.queryByText('20.0°C')).toBeNull();
    expect(screen.queryByText(/^0 dashboard\.tenant_info\.wind_unit/)).toBeNull();
  });

  it('keeps its retry off while the wait the weather service asked for lasts', () => {
    const onRetryWeather = vi.fn();
    const failed = (at: number) => conditions({ state: 'failed', retryWait: { retryAfter: 45, at } });
    const { unmount } = render(<TenantInfoWidget weather={failed(Date.now())} onRetryWeather={onRetryWeather} />);
    const waiting = screen.getByRole('button', { name: /retry_in/ });
    expect(waiting).toBeDisabled();
    fireEvent.click(waiting);
    expect(onRetryWeather).not.toHaveBeenCalled();
    unmount();
    render(<TenantInfoWidget weather={failed(Date.now() - 46_000)} onRetryWeather={onRetryWeather} />);
    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    expect(onRetryWeather).toHaveBeenCalledTimes(1);
  });

  it('says so when the card could not load, and when there is nothing configured', () => {
    const onRetryWeather = vi.fn();
    const { rerender } = render(<TenantInfoWidget weather={conditions({ state: 'failed' })} onRetryWeather={onRetryWeather} />);
    expect(screen.getByRole('alert')).toHaveTextContent('dashboard.weather_load_failed');
    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    expect(onRetryWeather).toHaveBeenCalledTimes(1);
    rerender(<TenantInfoWidget weather={conditions({ state: 'empty' })} onRetryWeather={onRetryWeather} />);
    expect(screen.getByText('dashboard.configure_parcel_weather')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('TenantInfoWidget greeting', () => {
  const ready = conditions({ tempC: 20, windKmh: 5 });

  it('names the role the user knows, never an internal role id', () => {
    session.roles = ['default-roles-acme', 'offline_access', 'Farmer'];
    const { unmount } = render(<TenantInfoWidget weather={ready} onRetryWeather={vi.fn()} />);
    expect(screen.getByText('dashboard.tenant_info.role.Farmer')).toBeTruthy();
    expect(screen.queryByText('default-roles-acme')).toBeNull();
    unmount();
    session.roles = ['default-roles-acme'];
    render(<TenantInfoWidget weather={ready} onRetryWeather={vi.fn()} />);
    expect(screen.getByText('dashboard.tenant_info.role_label_user')).toBeTruthy();
    expect(screen.queryByText('default-roles-acme')).toBeNull();
    session.roles = undefined;
  });

  it('writes the date in the page language', () => {
    session.language = 'fr';
    const { unmount } = render(<TenantInfoWidget weather={ready} onRetryWeather={vi.fn()} />);
    const french = new Date().toLocaleDateString('fr', { weekday: 'long', day: 'numeric', month: 'long' });
    expect(screen.getByText(french)).toBeTruthy();
    unmount();
    session.language = 'en';
  });
});
