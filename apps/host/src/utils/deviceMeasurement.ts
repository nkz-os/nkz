import { formatReading } from './formatReading';

/**
 * Current readings of a sensor, out of its `DeviceMeasurement` entities (one per channel).
 * Both stored shapes are read by the same rule as `nkz_platform_sdk.read_device_measurement`:
 * legacy (`controlledProperty` is the channel, `measurementType` the magnitude) and SDM (`name` is
 * the channel, `controlledProperty` the magnitude, `measurementType` the statistic).
 */
export interface DeviceReading {
  channel: string;
  value: number | string;
  unit: string | null;
  /** When the sensor measured it, ISO; never the moment it was fetched. */
  observedAt: string | null;
  /** Channels with the minimum and the maximum of each window, when the sensor sends them. */
  low?: string;
  high?: string;
}

type Entity = Record<string, unknown>;

const DEVICE = 'https://smartdatamodels.org/dataModel.Device/';
const KEYS = {
  name: ['name', 'https://schema.org/name', 'https://smartdatamodels.org/name'],
  controlledProperty: ['controlledProperty', `${DEVICE}controlledProperty`],
  measurementType: ['measurementType', `${DEVICE}measurementType`],
  numValue: ['numValue', `${DEVICE}numValue`],
  textValue: ['textValue', `${DEVICE}textValue`],
  dateObserved: ['dateObserved', 'https://smartdatamodels.org/dateObserved'],
};

const STATISTICS = new Set(['min', 'max', 'stddev']);
const MEASUREMENT_TYPES = new Set(['instant', 'mean', 'last', 'sum', ...STATISTICS]);

/** Symbols of the UN/CEFACT codes the platform writes (services/common/unit_codes.py). */
const UNIT_SYMBOLS: Record<string, string> = {
  P1: '%', CEL: '°C', D54: 'W/m²', '4H': 'µm', MMT: 'mm', CMT: 'cm', MTR: 'm', MTS: 'm/s', KMH: 'km/h',
  A97: 'hPa', KPA: 'kPa', MPA: 'MPa', BAR: 'bar', DD: '°', LTR: 'L', E32: 'L/h', VLT: 'V', AMP: 'A',
  KWT: 'kW', KWH: 'kWh', KVR: 'kvar', KGM: 'kg', HAR: 'ha', HUR: 'h', SEC: 's', NA: 'mg/kg', Q30: 'pH',
  DBM: 'dBm', RPM: 'rpm',
};

const first = (e: Entity, keys: string[]): unknown => keys.map((k) => e[k]).find((v) => v !== undefined);
const valueOf = (attr: unknown): unknown => (attr !== null && typeof attr === 'object' ? (attr as Entity).value : attr);
const text = (v: unknown): string | null => (typeof v === 'string' && v !== '' ? v : null);

/** C62 («one») is what a unit without a code is stored as, so it says nothing. */
export function unitSymbol(code: unknown): string | null {
  const c = text(code);
  return c === null || c === 'C62' ? null : UNIT_SYMBOLS[c] ?? c;
}

interface Channel extends DeviceReading { magnitude: string; statistic: string | null }

function readChannel(e: Entity): Channel | null {
  const nameAttr = first(e, KEYS.name);
  const controlled = text(valueOf(first(e, KEYS.controlledProperty)));
  const type = text(valueOf(first(e, KEYS.measurementType)));
  const channel = nameAttr === undefined ? controlled : text(valueOf(nameAttr));
  const num = first(e, KEYS.numValue);
  const numeric = valueOf(num);
  const value = numeric ?? valueOf(first(e, KEYS.textValue));
  if (channel === null || (typeof value !== 'number' && typeof value !== 'string')) return null;

  const sdm = nameAttr !== undefined && type !== null && MEASUREMENT_TYPES.has(type);
  const magnitude = (sdm ? controlled : type) ?? channel;
  const unitCode = numeric != null && num !== null && typeof num === 'object' ? (num as Entity).unitCode : null;
  return {
    channel,
    value,
    unit: unitSymbol(unitCode),
    observedAt: text(valueOf(first(e, KEYS.dateObserved))),
    magnitude,
    statistic: sdm ? (STATISTICS.has(type) ? type : null)
      : ['Min', 'Max', 'StdDev'].find((suffix) => channel === magnitude + suffix)?.toLowerCase() ?? null,
  };
}

/** Milliseconds of an ISO date, -Infinity when it cannot be read. */
export function timeOf(iso: string | null): number {
  const t = iso === null ? NaN : Date.parse(iso);
  return Number.isNaN(t) ? -Infinity : t;
}

/**
 * One reading per magnitude channel, newest one kept if a channel comes twice. The minimum, maximum
 * and deviation of a window are left out, unless the magnitude has nothing else to show.
 */
export function deviceReadings(entities: unknown[]): DeviceReading[] {
  const newest = new Map<string, Channel>();
  for (const e of entities) {
    const c = e !== null && typeof e === 'object' ? readChannel(e as Entity) : null;
    const seen = c && newest.get(c.channel);
    if (c && (!seen || timeOf(c.observedAt) > timeOf(seen.observedAt))) newest.set(c.channel, c);
  }
  const all = [...newest.values()];
  const measured = new Set(all.filter((c) => !c.statistic).map((c) => c.magnitude));
  // Only of the one channel of a magnitude: with two, whose minimum it is cannot be told.
  const extreme = (c: Channel, statistic: string) => (c.statistic === null && all.filter((o) => !o.statistic && o.magnitude === c.magnitude).length === 1
    ? all.find((o) => o.magnitude === c.magnitude && o.statistic === statistic)?.channel : undefined);
  return all
    .filter((c) => !c.statistic || !measured.has(c.magnitude))
    .sort((a, b) => a.channel.localeCompare(b.channel))
    .map((c) => ({ channel: c.channel, value: c.value, unit: c.unit, observedAt: c.observedAt, low: extreme(c, 'min'), high: extreme(c, 'max') }));
}

/** Browsers carry no Basque number format; it is written as the Spanish one. */
export function formatValue(value: number | string, language: string): string {
  return typeof value === 'number'
    ? Number(formatReading(value)).toLocaleString(language === 'eu' ? 'es' : language, { maximumFractionDigits: 20, useGrouping: false })
    : value;
}

/** How old a reading is, as a translation key and its number. A time ahead of this clock is now. */
export function readingAge(iso: string | null, now: number): { key: 'now' | 'minutes' | 'hours' | 'days'; n: number } | null {
  const t = timeOf(iso);
  if (t === -Infinity) return null;
  const minutes = Math.floor((now - t) / 60_000);
  if (minutes < 1) return { key: 'now', n: 0 };
  if (minutes < 60) return { key: 'minutes', n: minutes };
  if (minutes < 48 * 60) return { key: 'hours', n: Math.floor(minutes / 60) };
  return { key: 'days', n: Math.floor(minutes / 1440) };
}

type Translate = (key: string, params?: Record<string, unknown>) => string;

/** A magnitude's name; one without a translation is its channel in words: `stemDiameter1` -> `stem Diameter 1`. */
export function magnitudeName(t: Translate, channel: string): string {
  const key = `viewer.magnitude.${channel}`;
  const name = t(key);
  return name === key ? channel.replace(/([a-z])([A-Z0-9])/g, '$1 $2') : name;
}

export function ageText(t: Translate, iso: string | null, now: number): string | null {
  const a = readingAge(iso, now);
  return a && t(`viewer.telemetry.age_${a.key}`, { n: a.n });
}

export const newestTime = (readings: DeviceReading[]): string | null =>
  readings.reduce<string | null>((top, r) => (timeOf(r.observedAt) > timeOf(top) ? r.observedAt : top), null);

export type AgeBand = 'live' | 'late' | 'old';

/** Three hours, so that a sensor that sends every hour is not called old. No time is old. */
export function ageBand(iso: string | null, now: number): AgeBand {
  const age = now - timeOf(iso);
  return age < 15 * 60_000 ? 'live' : age < 3 * 3_600_000 ? 'late' : 'old';
}

/** The context has two names for the link to the sensor, so either may come back, or their address. */
const DEVICE_LINKS = ['refDevice', 'hasDevice', `${DEVICE}hasDevice`, `${DEVICE}refDevice`];

function deviceOf(e: Entity): string | null {
  for (const key of DEVICE_LINKS) {
    const ref = e[key];
    const id = text(ref !== null && typeof ref === 'object' ? (ref as Entity).object ?? (ref as Entity).value : ref);
    if (id !== null) return id;
  }
  return null;
}

/** Measurements by the sensor that made them. */
export function measurementsByDevice(entities: unknown[]): Map<string, unknown[]> {
  const byDevice = new Map<string, unknown[]>();
  for (const e of entities) {
    if (e === null || typeof e !== 'object') continue;
    const id = deviceOf(e as Entity);
    if (id !== null) byDevice.set(id, [...(byDevice.get(id) ?? []), e]);
  }
  return byDevice;
}
