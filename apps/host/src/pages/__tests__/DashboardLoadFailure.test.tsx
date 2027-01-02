/**
 * Dashboard page: a card whose request failed shows the failure with a retry,
 * never its empty state or a zero. The empty state stays for a correct empty
 * answer (negative control).
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { DashboardImproved as Dashboard } from '../DashboardImproved';
import type { DashboardCall, DashboardData } from '@/hooks/dashboard/useDashboardData';

const hook = vi.hoisted(() => ({ data: null as unknown, weatherModule: 'installed' }));
const retryFailed = vi.fn(() => Promise.resolve());

vi.mock('@/hooks/useModuleStatus', () => ({ useModuleStatus: () => hook.weatherModule }));
vi.mock('@/components/modules/ActivateModuleHere', () => ({ ActivateModuleHere: () => <div data-testid="activate" /> }));
vi.mock('@/hooks/dashboard/useDashboardData', () => ({ useDashboardData: () => hook.data }));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({ user: { tenant: 'tenant-a', roles: ['Farmer'] }, hasAnyRole: () => false }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock('@/components/Layout', () => ({ Layout: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock('@/context/SlotRegistry', () => ({ SlotRegistryProvider: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('@/components/SlotRenderer', () => ({ SlotRenderer: () => null }));
vi.mock('@/components/EntityWizard', () => ({ EntityWizard: () => null }));
vi.mock('@/components/WeatherWidget', () => ({ WeatherWidget: () => null }));
vi.mock('@/components/WeatherAgroPanel', () => ({ WeatherAgroPanel: () => null }));
vi.mock('@/components/dashboard/TenantInfoWidget', () => ({ TenantInfoWidget: () => null }));

const none: Record<DashboardCall, boolean> = {
  robots: false, sensors: false, parcels: false, machines: false, livestock: false,
  weatherStations: false, expiration: false, usage: false,
};

const data = (
  failed: Partial<Record<DashboardCall, boolean>> = {},
  loaded: Partial<Record<DashboardCall, boolean>> = {},
): DashboardData => ({
  robots: [], sensors: [], parcels: [], machines: [], livestock: [], weatherStations: [],
  isLoading: false, expirationInfo: null, tenantUsage: null,
  loadData: () => Promise.resolve(),
  failed: { ...none, ...failed },
  loaded: { ...none, ...loaded },
  retryFailed,
});

// call → [card title, empty-state text of the real card]
const CARDS: [DashboardCall, string, string][] = [
  ['sensors', 'dashboard.environmental_sensors', 'sensors.no_sensors_registered'],
  ['parcels', 'dashboard.registered_parcels', 'dashboard.no_parcels'],
  ['machines', 'dashboard.machines.title', 'dashboard.machines.no_machines'],
  ['livestock', 'dashboard.livestock.title', 'dashboard.livestock.no_animals'],
  ['weatherStations', 'dashboard.weather.title', 'dashboard.weather.no_stations'],
];

beforeEach(() => { retryFailed.mockClear(); hook.weatherModule = 'installed'; window.localStorage.clear(); });

describe('Dashboard cards on a failed request', () => {
  it.each(CARDS)('%s: shows the failure with retry instead of the empty state', (call, title, empty) => {
    hook.data = data({ [call]: true });
    render(<Dashboard />);

    const alert = screen.getByRole('alert');
    expect(within(alert).getByText(title)).toBeTruthy();
    expect(within(alert).getByText('dashboard.load_failed')).toBeTruthy();
    expect(screen.queryByText(empty)).toBeNull();

    fireEvent.click(within(alert).getByRole('button', { name: 'retry' }));
    expect(retryFailed).toHaveBeenCalledTimes(1);
  });

  it.each(CARDS)('%s: keeps the empty state for a correct empty answer', (_call, _title, empty) => {
    hook.data = data();
    render(<Dashboard />);

    expect(screen.getByText(empty)).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each(['expiration', 'usage'] as DashboardCall[])('plan summary: %s failed shows the failure, not "no expiration data"', (call) => {
    hook.data = data({ [call]: true });
    render(<Dashboard />);

    const alert = screen.getByRole('alert');
    expect(within(alert).getByText('dashboard.plan.title')).toBeTruthy();
    expect(screen.queryByText('dashboard.plan.no_expiration_data')).toBeNull();
  });

  it('plan summary: a correct answer without a plan window keeps its own text', () => {
    hook.data = data();
    render(<Dashboard />);

    expect(screen.getByText('dashboard.plan.no_expiration_data')).toBeTruthy();
  });

  // A refresh that fails after a good answer keeps the card and its data.
  it.each(CARDS)('%s: keeps the card with a "could not refresh" note when a later attempt fails', (call, _title, empty) => {
    hook.data = data({ [call]: true }, { [call]: true });
    render(<Dashboard />);

    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText(empty)).toBeTruthy();
    const note = screen.getByRole('status');
    expect(within(note).getByText('dashboard.refresh_failed')).toBeTruthy();
    fireEvent.click(within(note).getByRole('button', { name: 'retry' }));
    expect(retryFailed).toHaveBeenCalledTimes(1);
  });

  it('shows no note when nothing failed', () => {
    hook.data = data({}, { parcels: true, sensors: true });
    render(<Dashboard />);

    expect(screen.queryByRole('status')).toBeNull();
  });

  it('plan summary: usage not available for the role keeps the plan card', () => {
    // What the hook gives a user who may not read usage: no figures, no failure.
    hook.data = { ...data({}, { expiration: true }), tenantUsage: null };
    render(<Dashboard />);

    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getAllByText('dashboard.plan.title').length).toBe(1);
  });

  // The big figure of a KPI card, found from its title.
  const figure = (title: string) =>
    screen.getAllByText(title)[0].closest('div')!.querySelector('.text-3xl')!.textContent;

  it('metrics show a dash, never a zero, for a failed count', () => {
    hook.data = data({ parcels: true });
    render(<Dashboard />);

    expect(figure('dashboard.registered_parcels')).toBe('—');
    expect(figure('dashboard.registered_entities')).toBe('—');
    expect(figure('dashboard.active_sensors')).toBe('0');
  });

  it('counts as active only the sensors heard from in the last minutes, not every registered one', () => {
    const heard = (minutes: number) => ({ id: `s${minutes}`, batteryLevel: { value: 1, observedAt: new Date(Date.now() - minutes * 60_000).toISOString() } });
    hook.data = { ...data({}, { sensors: true }), sensors: [heard(1), heard(5), heard(90), { id: 'never' }] as never };
    render(<Dashboard />);
    expect(figure('dashboard.active_sensors')).toBe('2');
  });

  it('metrics keep the last count when a later attempt fails', () => {
    hook.data = data({ parcels: true }, { parcels: true });
    render(<Dashboard />);

    expect(figure('dashboard.registered_parcels')).toBe('0');
    expect(figure('dashboard.registered_entities')).toBe('0');
  });

  it('metrics show the real zero for a correct empty answer', () => {
    hook.data = data();
    render(<Dashboard />);

    expect(figure('dashboard.registered_parcels')).toBe('0');
    expect(figure('dashboard.registered_entities')).toBe('0');
  });
});

describe('Weather module not active', () => {
  const settled = { parcels: true, sensors: true };
  const started = () => ({ ...data({}, settled), parcels: [{ id: 'p1' }] as never, sensors: [{ id: 's1' }] as never });
  const offers = () => screen.queryAllByTestId('activate').map((el) => el.closest('li')?.dataset.step ?? 'card');

  it('an account past its first steps finds the way to activate it by the weather card', () => {
    hook.weatherModule = 'missing';
    hook.data = started();
    render(<Dashboard />);
    expect(offers()).toEqual(['card']);
  });

  it('with the first steps on screen it is offered only there', () => {
    hook.weatherModule = 'missing';
    hook.data = { ...started(), sensors: [] };
    render(<Dashboard />);
    expect(offers()).toEqual(['weather']);
  });

  it.each(['installed', 'loading', 'unavailable'])('by the card, never when it is %s', (status) => {
    hook.weatherModule = status;
    hook.data = started();
    render(<Dashboard />);
    expect(offers()).toEqual([]);
  });

  it('not while the dashboard loads', () => {
    hook.weatherModule = 'missing';
    hook.data = { ...started(), isLoading: true };
    render(<Dashboard />);
    expect(offers()).toEqual([]);
  });
});
