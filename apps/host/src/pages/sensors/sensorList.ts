/**
 * The Sensors list as rows: each sensor with its datalogger, its parcel and the day it was installed,
 * in the order the person asked for. Nothing here reads the network.
 */
import { readParcelLinks } from '@/utils/parcelLinks';

export type SensorStatus = 'online' | 'warning' | 'offline' | 'unknown';
export type SortKey = 'name' | 'logger' | 'parcel' | 'status' | 'lastSignal' | 'installed';
export type SortDirection = 'asc' | 'desc';
export interface SensorSort { key: SortKey; direction: SortDirection }

/** The part of a datalogger the list needs. Its MQTT account is not part of it. */
export interface LoggerSummary {
  id: string;
  name: string;
  kind: string;
  status: string;
  createdAt: string | null;
  deviceUrns: string[];
}

export interface SensorRow<S> {
  sensor: S;
  id: string;
  name: string;
  status: SensorStatus;
  lastSignal: string | null;
  /** Null: the sensor hangs from no datalogger. */
  logger: { id: string; name: string } | null;
  parcelId: string | null;
  /** Null: no parcel, or its name could not be read. The identifier is never shown in its place. */
  parcelName: string | null;
  installed: string | null;
}

interface SensorLike { id: string; name?: { value?: unknown }; [key: string]: unknown }

/** Filter value for "sensors of no datalogger". */
export const NO_LOGGER = 'none';

const STATUS_ORDER: Record<SensorStatus, number> = { online: 0, warning: 1, offline: 2, unknown: 3 };

export function toLoggerSummary(raw: {
  id: string; name: string; kind: string; status: string; created_at?: string | null;
  devices?: Array<{ deviceUrn: string }>;
}): LoggerSummary {
  return {
    id: raw.id, name: raw.name, kind: raw.kind, status: raw.status, createdAt: raw.created_at ?? null,
    deviceUrns: (raw.devices ?? []).map((device) => device.deviceUrn),
  };
}

/** The most recent time any attribute of the sensor was observed. */
export function lastSignalOf(sensor: object): string | null {
  let last: string | null = null;
  for (const value of Object.values(sensor)) {
    const at = value && typeof value === 'object' ? (value as { observedAt?: unknown }).observedAt : undefined;
    if (typeof at === 'string' && at && (!last || at > last)) last = at;
  }
  return last;
}

export function statusOf(lastSignal: string | null, now: number = Date.now()): SensorStatus {
  if (!lastSignal) return 'unknown';
  const at = Date.parse(lastSignal);
  if (Number.isNaN(at)) return 'unknown';
  const minutes = (now - at) / 60000;
  if (minutes < 15) return 'online';
  if (minutes < 60) return 'warning';
  return 'offline';
}

/** `dateInstalled` as stored: a plain value or a typed date. Anything that is not a date is no date. */
export function installedOf(sensor: object): string | null {
  const attribute = (sensor as { dateInstalled?: unknown }).dateInstalled;
  const value = attribute && typeof attribute === 'object' ? (attribute as { value?: unknown }).value : attribute;
  const text = value && typeof value === 'object' ? (value as { '@value'?: unknown })['@value'] : value;
  return typeof text === 'string' && !Number.isNaN(Date.parse(text)) ? text : null;
}

export function buildRows<S extends SensorLike>(
  sensors: S[],
  loggers: LoggerSummary[],
  parcelNames: Map<string, string>,
  now: number = Date.now(),
): SensorRow<S>[] {
  const loggerOf = new Map<string, { id: string; name: string }>();
  for (const logger of loggers) {
    for (const urn of logger.deviceUrns) loggerOf.set(urn, { id: logger.id, name: logger.name });
  }
  return sensors.map((sensor) => {
    const lastSignal = lastSignalOf(sensor);
    const parcelId = readParcelLinks(sensor)[0] ?? null;
    const name = sensor.name?.value;
    return {
      sensor,
      id: sensor.id,
      name: typeof name === 'string' ? name : '',
      status: statusOf(lastSignal, now),
      lastSignal,
      logger: loggerOf.get(sensor.id) ?? null,
      parcelId,
      parcelName: (parcelId && parcelNames.get(parcelId)) || null,
      installed: installedOf(sensor),
    };
  });
}

export function filterRows<S>(rows: SensorRow<S>[], term: string, loggerId: string | null): SensorRow<S>[] {
  const wanted = term.trim().toLowerCase();
  return rows.filter((row) => {
    if (loggerId === NO_LOGGER ? row.logger !== null : loggerId !== null && row.logger?.id !== loggerId) return false;
    if (!wanted) return true;
    return [row.name, row.id, row.logger?.name, row.parcelName].some((text) => (text ?? '').toLowerCase().includes(wanted));
  });
}

function sortValue<S>(row: SensorRow<S>, key: SortKey): string | number | null {
  switch (key) {
    case 'name': return row.name.toLowerCase() || null;
    case 'logger': return row.logger?.name.toLowerCase() ?? null;
    case 'parcel': return row.parcelName?.toLowerCase() ?? null;
    case 'status': return STATUS_ORDER[row.status];
    case 'lastSignal': return row.lastSignal;
    case 'installed': return row.installed;
  }
}

/** Names with numbers in the order people count: «Probe 2» before «Probe 10». */
const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });

/** Rows without the value go last in both directions; equal values keep the order of the names. */
export function sortRows<S>(rows: SensorRow<S>[], sort: SensorSort): SensorRow<S>[] {
  const sign = sort.direction === 'asc' ? 1 : -1;
  const byName = (a: SensorRow<S>, b: SensorRow<S>) => natural(a.name, b.name) || a.id.localeCompare(b.id);
  return [...rows].sort((a, b) => {
    const left = sortValue(a, sort.key);
    const right = sortValue(b, sort.key);
    if (left === null || right === null) return left === right ? byName(a, b) : left === null ? 1 : -1;
    const order = typeof left === 'number' && typeof right === 'number' ? left - right : natural(String(left), String(right));
    return order === 0 ? byName(a, b) : order * sign;
  });
}

/** Clicking the column already sorted by turns it round; another column starts ascending. */
export function nextSort(current: SensorSort, key: SortKey): SensorSort {
  if (current.key !== key) return { key, direction: 'asc' };
  return { key, direction: current.direction === 'asc' ? 'desc' : 'asc' };
}
