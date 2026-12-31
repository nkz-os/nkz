// Datalogger link: give a sensor recognised from before pairing a profile of its own (installer role).
import api from './api';

const BASE = '/api/sensors';
const enc = encodeURIComponent;

/** The sensor has its own profile now (`adopted`) or already had one (`already_adopted`). */
export interface AdoptDone {
  sensorUid: string;
  result: 'adopted' | 'already_adopted';
  entityId: string;
  profileFrom?: string;
  profileTo?: string;
  /** Only with `adopted`. False means what the logger publishes changed, which must not happen. */
  routingUnchanged?: boolean;
  /** The sensor IS converted, but the logger's routing document could not be rebuilt yet. */
  /** `error` is the server's message, not a code. */
  routingError?: { status: number; error: string; step: string | null };
}

/** One sensor of a whole-logger conversion that was not converted. */
export interface AdoptFailed {
  sensorUid: string;
  result: 'failed';
  status: number | null;
  error: string | null;
  step: string | null;
}

/** A sensor the whole-logger call left alone: an outputs change of its own is not finished. */
export interface AdoptWaiting {
  sensorUid: string;
  result: 'pending';
  error: 'device_update_pending';
}

export type AdoptEntry = AdoptDone | AdoptFailed | AdoptWaiting;

/** Convert one sensor. A failure leaves the button in place and the same call can be repeated. */
export async function adoptSensor(id: string, sensorUid: string): Promise<AdoptDone> {
  const res = await api.post(`${BASE}/dataloggers/${enc(id)}/link/sensors/${enc(sensorUid)}/adopt`);
  return res.data;
}

/** Convert every connected sensor of the logger; one failure stops neither the rest nor what was done. */
export async function adoptAllSensors(id: string): Promise<{ dataloggerId: string; sensors: AdoptEntry[] }> {
  const res = await api.post(`${BASE}/dataloggers/${enc(id)}/link/adopt`);
  return res.data;
}
