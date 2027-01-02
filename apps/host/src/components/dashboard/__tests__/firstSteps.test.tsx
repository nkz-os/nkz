import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { firstSteps, firstStepsHidden, hideFirstSteps, type FirstStepsInput } from '../firstSteps';
import { FirstStepsCard } from '../FirstStepsCard';
import { ParcelsOverviewCard } from '../ParcelsOverviewCard';

vi.mock('@/components/modules/ActivateModuleHere', () => ({
  ActivateModuleHere: ({ moduleId }: { moduleId: string }) => <div data-testid="activate">{moduleId}</div>,
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

const answered = (count: number) => ({ loaded: true, failed: false, count });
const newAccount: FirstStepsInput = {
  isLoading: false, parcels: answered(0), sensors: answered(0), weather: 'empty', weatherModule: 'installed', hidden: false,
};
const statuses = (input: FirstStepsInput) => firstSteps(input)?.steps.map((step) => `${step.id}:${step.status}`);

describe('firstSteps', () => {
  it('a new account starts on the parcel', () => {
    expect(statuses(newAccount)).toEqual(['parcel:active', 'weather:pending', 'sensor:pending']);
    expect(firstSteps(newAccount)?.done).toBe(0);
  });

  it('with a parcel and its weather on screen, the sensor is next', () => {
    const input = { ...newAccount, parcels: answered(1), weather: 'ready' as const };
    expect(statuses(input)).toEqual(['parcel:done', 'weather:done', 'sensor:active']);
    expect(firstSteps(input)?.done).toBe(2);
  });

  it('weather still loading is the step in hand', () => {
    expect(statuses({ ...newAccount, parcels: answered(1), weather: 'loading' }))
      .toEqual(['parcel:done', 'weather:active', 'sensor:pending']);
  });

  it('no weather data yet does not hold the sensor step back, and says so', () => {
    const input = { ...newAccount, parcels: answered(1), weather: 'empty' as const };
    expect(statuses(input)).toEqual(['parcel:done', 'weather:pending', 'sensor:active']);
    expect(firstSteps(input)?.weatherHasNoData).toBe(true);
  });

  it('a failed weather read is neither done nor blamed on the user', () => {
    const input = { ...newAccount, parcels: answered(1), weather: 'failed' as const };
    expect(statuses(input)).toEqual(['parcel:done', 'weather:pending', 'sensor:active']);
    expect(firstSteps(input)?.weatherHasNoData).toBe(false);
  });

  it('without the weather module the step is never done, and holds nothing back', () => {
    for (const weatherModule of ['missing', 'unavailable'] as const) {
      for (const weather of ['loading', 'ready', 'empty', 'failed'] as const) {
        const input = { ...newAccount, parcels: answered(1), weather, weatherModule };
        expect(statuses(input)).toEqual(['parcel:done', 'weather:pending', 'sensor:active']);
        expect(firstSteps(input)).toMatchObject({ done: 1, weatherNeedsModule: true, weatherHasNoData: false });
      }
    }
    expect(firstSteps({ ...newAccount, weatherModule: 'missing' })?.weatherNeedsModule).toBe(false);
    expect(firstSteps({ ...newAccount, parcels: answered(1) })?.weatherNeedsModule).toBe(false);
  });

  it('weather is never done without a parcel', () => {
    expect(statuses({ ...newAccount, weather: 'ready' })).toEqual(['parcel:active', 'weather:pending', 'sensor:pending']);
  });

  it('an account with a parcel and a sensor never sees the list, whatever the weather says', () => {
    for (const weather of ['loading', 'ready', 'empty', 'failed'] as const) {
      expect(firstSteps({ ...newAccount, parcels: answered(3), sensors: answered(1), weather })).toBeNull();
    }
  });

  it('shows nothing while loading, before an answer, after a failed read or once hidden', () => {
    expect(firstSteps({ ...newAccount, isLoading: true })).toBeNull();
    expect(firstSteps({ ...newAccount, weatherModule: 'loading' })).toBeNull();
    expect(firstSteps({ ...newAccount, parcels: { loaded: false, failed: false, count: 0 } })).toBeNull();
    expect(firstSteps({ ...newAccount, parcels: { loaded: true, failed: true, count: 0 } })).toBeNull();
    expect(firstSteps({ ...newAccount, sensors: { loaded: false, failed: false, count: 0 } })).toBeNull();
    expect(firstSteps({ ...newAccount, sensors: { loaded: true, failed: true, count: 0 } })).toBeNull();
    expect(firstSteps({ ...newAccount, hidden: true })).toBeNull();
  });
});

describe('hiding the list', () => {
  beforeEach(() => window.localStorage.clear());

  it('is kept per organisation and user', () => {
    expect(firstStepsHidden('tenant-a', 'user-1')).toBe(false);
    hideFirstSteps('tenant-a', 'user-1');
    expect(firstStepsHidden('tenant-a', 'user-1')).toBe(true);
    expect(firstStepsHidden('tenant-a', 'user-2')).toBe(false);
    expect(firstStepsHidden('tenant-b', 'user-1')).toBe(false);
  });

  it('without a known organisation or user nothing is stored and nothing is hidden', () => {
    hideFirstSteps(undefined, 'user-1');
    hideFirstSteps('tenant-a', null);
    expect(window.localStorage.length).toBe(0);
    expect(firstStepsHidden(undefined, 'user-1')).toBe(false);
  });
});

describe('FirstStepsCard', () => {
  const handlers = () => ({
    onCreateParcel: vi.fn(), onSeeWeather: vi.fn(), onConnectSensor: vi.fn(), onInviteTeam: vi.fn(), onHide: vi.fn(),
  });
  const show = (input: FirstStepsInput, roles: { canConnectSensor: boolean; canInviteTeam: boolean }) => {
    const on = handlers();
    render(<FirstStepsCard steps={firstSteps(input)!} {...roles} {...on} />);
    return on;
  };
  const sensorNext = { ...newAccount, parcels: answered(1), weather: 'ready' as const };
  const names = () => screen.queryAllByRole('button').map((button) => button.textContent);

  it('a new account gets one thing to do: create the parcel', () => {
    const on = show(newAccount, { canConnectSensor: true, canInviteTeam: true });
    expect(screen.getByRole('heading', { name: 'dashboard.first_steps.title' })).toBeTruthy();
    expect(names()).toEqual(['dashboard.first_steps.hide', 'dashboard.first_steps.parcel.action']);
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.first_steps.parcel.action' }));
    expect(on.onCreateParcel).toHaveBeenCalledTimes(1);
  });

  it('who may register devices gets the button to connect a sensor', () => {
    const on = show(sensorNext, { canConnectSensor: true, canInviteTeam: false });
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.first_steps.sensor.action' }));
    expect(on.onConnectSensor).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('dashboard.first_steps.sensor.ask_admin')).toBeNull();
    expect(screen.queryByRole('button', { name: 'dashboard.first_steps.team.action' })).toBeNull();
  });

  it('who may not is told to ask, with no button that leads nowhere', () => {
    show(sensorNext, { canConnectSensor: false, canInviteTeam: false });
    expect(screen.getByText('dashboard.first_steps.sensor.ask_admin')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'dashboard.first_steps.sensor.action' })).toBeNull();
  });

  it('who manages users also gets the way to their team', () => {
    const on = show(sensorNext, { canConnectSensor: true, canInviteTeam: true });
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.first_steps.team.action' }));
    expect(on.onInviteTeam).toHaveBeenCalledTimes(1);
  });

  it('offers to activate the weather in its step, next to the sensor one, and only then', () => {
    show({ ...sensorNext, weatherModule: 'missing' }, { canConnectSensor: true, canInviteTeam: false });
    expect(screen.getByTestId('activate').closest('li')?.dataset.step).toBe('weather');
    expect(names()).toEqual(['dashboard.first_steps.hide', 'dashboard.first_steps.sensor.action']);
  });

  it('with the module active the step leads to the weather page', () => {
    const on = show(sensorNext, { canConnectSensor: true, canInviteTeam: false });
    expect(screen.queryByTestId('activate')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.first_steps.weather.action' }));
    expect(on.onSeeWeather).toHaveBeenCalledTimes(1);
  });

  it('says when there is no weather data yet, and hides on request', () => {
    const on = show({ ...newAccount, parcels: answered(1) }, { canConnectSensor: true, canInviteTeam: false });
    expect(screen.getByText('dashboard.first_steps.weather.no_data')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.first_steps.hide' }));
    expect(on.onHide).toHaveBeenCalledTimes(1);
  });
});

describe('dashboard wiring', () => {
  const pages = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'pages');
  const roles = (source: string, name: string) =>
    source.match(new RegExp(`const ${name} = hasAnyRole\\(\\[([^\\]]*)\\]\\)`))?.[1].split(',').map((role) => role.trim()).sort();

  it('the sensor button follows the same roles as the new-sensor button of the sensors page', () => {
    const dashboard = readFileSync(join(pages, 'DashboardImproved.tsx'), 'utf8');
    const sensors = readFileSync(join(pages, 'Sensors.tsx'), 'utf8');
    expect(roles(dashboard, 'canManageDevices')).toEqual(roles(sensors, 'canEdit'));
    expect(roles(sensors, 'canEdit')?.length).toBeGreaterThan(0);
    expect(dashboard).toContain('canConnectSensor={canManageDevices}');
  });
});

describe('empty parcels card', () => {
  it('its button asks to add a parcel', () => {
    const onAdd = vi.fn();
    render(<ParcelsOverviewCard parcels={[]} onAdd={onAdd} />);
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.add_parcel' }));
    expect(onAdd).toHaveBeenCalledTimes(1);
  });
});
