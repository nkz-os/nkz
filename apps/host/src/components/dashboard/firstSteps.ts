import type { ModuleStatus } from '@/hooks/useModuleStatus';

/**
 * The three first steps of a new account, read from data the dashboard already has:
 * a parcel, the weather of that parcel and a sensor. Nothing here asks the server.
 */
export type FirstStepId = 'parcel' | 'weather' | 'sensor';
export type FirstStepStatus = 'done' | 'active' | 'pending';
export type WeatherState = 'loading' | 'ready' | 'empty' | 'failed';

export interface FirstStepsInput {
  isLoading: boolean;
  parcels: { loaded: boolean; failed: boolean; count: number };
  sensors: { loaded: boolean; failed: boolean; count: number };
  weather: WeatherState;
  /** The weather page belongs to a module the organisation may not have active. */
  weatherModule: ModuleStatus;
  hidden: boolean;
}

export interface FirstStep {
  id: FirstStepId;
  status: FirstStepStatus;
}

export interface FirstSteps {
  steps: FirstStep[];
  done: number;
  /** The parcel exists but nobody has weather data for its area yet. */
  weatherHasNoData: boolean;
  /** There is a parcel but the weather page cannot be opened: the step offers to activate it. */
  weatherNeedsModule: boolean;
}

/**
 * Null means "show nothing": hidden by the user, still loading, a list that did not
 * answer (a failed read is not "you have no parcels") or an account that already has
 * a parcel and a sensor.
 */
export function firstSteps(input: FirstStepsInput): FirstSteps | null {
  const { parcels, sensors } = input;
  if (input.hidden || input.isLoading || input.weatherModule === 'loading') return null;
  if (!parcels.loaded || parcels.failed || !sensors.loaded || sensors.failed) return null;

  const parcelDone = parcels.count > 0;
  const sensorDone = sensors.count > 0;
  if (parcelDone && sensorDone) return null;

  const weatherDone = parcelDone && input.weather === 'ready' && input.weatherModule === 'installed';
  // No data yet, a failed read or a module only an administrator activates: none holds the next step back.
  const weatherCanWait = input.weather === 'empty' || input.weather === 'failed' || input.weatherModule !== 'installed';

  let active: FirstStepId | null = null;
  if (!parcelDone) active = 'parcel';
  else if (!weatherDone && !weatherCanWait) active = 'weather';
  else if (!sensorDone) active = 'sensor';

  const status = (id: FirstStepId, done: boolean): FirstStepStatus =>
    done ? 'done' : active === id ? 'active' : 'pending';

  const steps: FirstStep[] = [
    { id: 'parcel', status: status('parcel', parcelDone) },
    { id: 'weather', status: status('weather', weatherDone) },
    { id: 'sensor', status: status('sensor', sensorDone) },
  ];
  return {
    steps,
    done: steps.filter((step) => step.status === 'done').length,
    weatherHasNoData: parcelDone && input.weather === 'empty' && input.weatherModule === 'installed',
    weatherNeedsModule: parcelDone && input.weatherModule !== 'installed',
  };
}

const key = (tenant: string, user: string) => `nkz.first-steps.hidden.${tenant}.${user}`;

/** "Hide" is kept in this browser, per organisation and user. Without storage it lasts the visit. */
export function firstStepsHidden(tenant: string | null | undefined, user: string | null | undefined): boolean {
  if (!tenant || !user) return false;
  try {
    return window.localStorage.getItem(key(tenant, user)) === '1';
  } catch {
    return false;
  }
}

export function hideFirstSteps(tenant: string | null | undefined, user: string | null | undefined): void {
  if (!tenant || !user) return;
  try {
    window.localStorage.setItem(key(tenant, user), '1');
  } catch {
    // Storage refused (private mode, quota): the card stays hidden for this visit only.
  }
}
