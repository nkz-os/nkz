// «Convert to own profile»: when the action is offered and what each answer tells the user.
import type { LinkRoutingState, LinkSensor } from '@/services/dataloggersApi';
import type { AdoptDone, AdoptEntry } from '@/services/dataloggersAdoptApi';
import { LINK_KEY } from './linkText';

/** A connected sensor with a device that still uses a shared profile, on a logger the platform routes. */
export function canAdopt(sensor: LinkSensor, routingState: LinkRoutingState | null): boolean {
  return routingState === 'platform'
    && sensor.state === 'connected'
    && sensor.deviceUrn !== null
    && !sensor.outputsEditable;
}

/** A conversion left half done: the same call finishes it; outputs are not edited or resent meanwhile. */
export function adoptIsPending(sensor: LinkSensor): boolean {
  return sensor.adoptPending === true;
}

export function adoptable(sensors: LinkSensor[], routingState: LinkRoutingState | null): LinkSensor[] {
  return sensors.filter((s) => canAdopt(s, routingState));
}

export type AdoptTone = 'success' | 'info' | 'warning' | 'error';

export interface AdoptMessage {
  tone: AdoptTone;
  /** Locale key under `dataloggers.link.adopt`. */
  key: string;
}

const key = (name: string) => `${LINK_KEY}.adopt.${name}`;

/** What a 200 answer for one sensor means. */
export function adoptDoneMessage(done: AdoptDone): AdoptMessage {
  if (done.result === 'already_adopted') return { tone: 'info', key: key('result.already_adopted') };
  // Converted, but what the logger publishes changed: never expected, so it is an error to report.
  if (done.routingUnchanged === false) return { tone: 'error', key: key('result.routing_changed') };
  if (done.routingError) return { tone: 'warning', key: key('result.routing_later') };
  return { tone: 'success', key: key('result.adopted') };
}

/** `again`: repeating the same call is the way out. `reload`: the status changed. `support`: do not retry. */
export type AdoptFailureKind = 'unchanged_routing' | 'adopt_pending' | 'busy' | 'support' | 'reload' | 'again' | 'forbidden' | 'too_long';

const BUSY = ['placement_in_progress', 'device_update_pending'];
/** Steps whose 409 means another operation holds the sensor for now. */
const BUSY_STEPS = ['device_profile', 'writer_move'];
// The three sentences below are compared exactly because the server gives them no code (they all
// arrive with step `profile`). Anything it words differently falls to `again`.
const SUPPORT = ['device_profile_mismatch', 'Device is on an instance profile of its own', 'device_not_on_datalogger'];
const RELOAD = [
  'link_not_active', 'sensor_not_connected', 'instance_profile_missing', 'sensor_changed',
  'Profile belongs to another device', 'Profile code is in use',
];

/** What a refusal means, from its status, `error` and `step` (per sensor, or an entry of the whole-logger call). */
export function adoptFailureKind(failure: { status: number | null; error: string | null; step: string | null }): AdoptFailureKind {
  const { status, error, step } = failure;
  if (status === 403) return 'forbidden';
  if (status === 409) {
    if (error === 'adopt_would_change_routing') return 'unchanged_routing';
    // Answer of an outputs change while a conversion is half done.
    if (error === 'adopt_pending') return 'adopt_pending';
    if (error !== null && SUPPORT.includes(error)) return 'support';
    if ((step !== null && BUSY_STEPS.includes(step)) || (error !== null && BUSY.includes(error))) return 'busy';
    if (error !== null && RELOAD.includes(error)) return 'reload';
  }
  if (status === 404) return 'reload';
  if (status === 400) return 'too_long';
  // 502 from an outside service, 500, or anything not named: the same call can be repeated.
  return 'again';
}

export function adoptFailureMessage(failure: { status: number | null; error: string | null; step: string | null }): AdoptMessage {
  return { tone: 'error', key: key(`error.${adoptFailureKind(failure)}`) };
}

export interface AdoptAllSummary {
  /** Sensors that changed profile in this call. */
  adopted: number;
  /** Sensors that changed, but with a warning or the routing error to show. */
  attention: number;
  failed: { sensorUid: string; message: AdoptMessage }[];
  /** Sensors left alone because another change of theirs is not finished; not a failure of this call. */
  inProgress: { sensorUid: string; message: AdoptMessage }[];
}

/** The whole-logger answer in numbers; sensors that already had their own profile are not counted. */
export function adoptAllSummary(entries: AdoptEntry[]): AdoptAllSummary {
  const summary: AdoptAllSummary = { adopted: 0, attention: 0, failed: [], inProgress: [] };
  for (const entry of entries) {
    if (entry.result === 'pending') {
      // An outputs change of this sensor is not finished: the server skips it, untouched.
      summary.inProgress.push({ sensorUid: entry.sensorUid, message: { tone: 'warning', key: key('error.outputs_pending') } });
    } else if (entry.result === 'failed') {
      const row = { sensorUid: entry.sensorUid, message: adoptFailureMessage(entry) };
      // Servers before the `pending` entry report the same case as a 409 failure.
      if (entry.status === 409 && entry.error === 'device_update_pending') {
        summary.inProgress.push({ sensorUid: entry.sensorUid, message: { tone: 'warning', key: key('error.outputs_pending') } });
      } else summary.failed.push(row);
    } else if (entry.result === 'adopted') {
      summary.adopted += 1;
      if (adoptDoneMessage(entry).tone !== 'success') summary.attention += 1;
    }
  }
  return summary;
}

/** The one line shown after converting every sensor. */
export function adoptAllMessage(summary: AdoptAllSummary): AdoptMessage {
  if (summary.failed.length > 0) return { tone: summary.adopted > 0 ? 'warning' : 'error', key: key('all.partial') };
  if (summary.inProgress.length > 0) return { tone: summary.adopted > 0 ? 'warning' : 'info', key: key('all.in_progress') };
  if (summary.attention > 0) return { tone: 'warning', key: key('all.attention') };
  if (summary.adopted === 0) return { tone: 'info', key: key('all.nothing') };
  return { tone: 'success', key: key('all.done') };
}
