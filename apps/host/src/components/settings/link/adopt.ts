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
export type AdoptFailureKind = 'unchanged_routing' | 'busy' | 'support' | 'reload' | 'again' | 'forbidden' | 'too_long';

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
}

/** The whole-logger answer in numbers; sensors that already had their own profile are not counted. */
export function adoptAllSummary(entries: AdoptEntry[]): AdoptAllSummary {
  const summary: AdoptAllSummary = { adopted: 0, attention: 0, failed: [] };
  for (const entry of entries) {
    if (entry.result === 'failed') {
      summary.failed.push({ sensorUid: entry.sensorUid, message: adoptFailureMessage(entry) });
    } else if (entry.result === 'adopted') {
      summary.adopted += 1;
      if (adoptDoneMessage(entry).tone !== 'success') summary.attention += 1;
    }
  }
  return summary;
}

/**
 * The whole-logger action. `finish`: a connected sensor has a device update pending, which may be a
 * conversion left half done; only the whole-logger call goes over every connected sensor and finishes it.
 * `all`: two or more sensors to convert and nothing pending.
 */
export function adoptAllAction(sensors: LinkSensor[], routingState: LinkRoutingState | null): 'all' | 'finish' | null {
  if (routingState !== 'platform') return null;
  if (sensors.some((s) => s.state === 'connected' && s.deviceUrn !== null && s.deviceUpdatePending)) return 'finish';
  return adoptable(sensors, routingState).length >= 2 ? 'all' : null;
}

/** The one line shown after converting every sensor. */
export function adoptAllMessage(summary: AdoptAllSummary): AdoptMessage {
  if (summary.failed.length > 0) return { tone: summary.adopted > 0 ? 'warning' : 'error', key: key('all.partial') };
  if (summary.attention > 0) return { tone: 'warning', key: key('all.attention') };
  if (summary.adopted === 0) return { tone: 'info', key: key('all.nothing') };
  return { tone: 'success', key: key('all.done') };
}
