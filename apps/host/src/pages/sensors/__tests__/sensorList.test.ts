/** The Sensors list as rows: datalogger, parcel and install date of each sensor, filtered and sorted. */
import { describe, expect, it } from 'vitest';
import {
  NO_LOGGER, buildRows, filterRows, installedOf, nextSort, sortRows, statusOf, toLoggerSummary,
} from '../sensorList';

const NOW = Date.parse('2027-01-01T12:00:00Z');
const urn = (id: string) => `urn:ngsi-ld:Device:acme:${id}`;
const parcel = (id: string) => `urn:ngsi-ld:AgriParcel:acme:${id}`;
const sensor = (id: string, extra: Record<string, unknown> = {}) => ({
  id: urn(id), type: 'Device', name: { type: 'Property', value: `Probe ${id}` }, ...extra,
});
const logger = (id: string, name: string, devices: string[]) => toLoggerSummary({
  id, name, kind: 'datak', status: 'active', created_at: '2026-12-01T00:00:00Z',
  devices: devices.map((d) => ({ deviceUrn: urn(d) })),
});
const names = (rows: Array<{ name: string }>) => rows.map((row) => row.name);

const sensors = [
  sensor('b', { controlledAsset: { type: 'Relationship', object: [parcel('p2')] }, dateInstalled: { type: 'Property', value: '2026-11-02T00:00:00Z' } }),
  sensor('a', { controlledAsset: { type: 'Relationship', object: [parcel('p1')] }, dateInstalled: { type: 'Property', value: { '@type': 'DateTime', '@value': '2026-12-20T00:00:00Z' } },
    temperature: { type: 'Property', value: 4, observedAt: '2027-01-01T11:58:00Z' } }),
  sensor('c'),
];
const loggers = [logger('l1', 'North mast', ['a']), logger('l2', 'Barn', ['b'])];
const parcels = new Map([[parcel('p1'), 'Upper field']]);
const rows = buildRows(sensors, loggers, parcels, NOW);

describe('sensor rows', () => {
  it('gives each sensor its datalogger, its parcel name and its install date', () => {
    const a = rows.find((row) => row.id === urn('a'))!;
    expect(a.logger).toEqual({ id: 'l1', name: 'North mast' });
    expect(a.parcelName).toBe('Upper field');
    expect(a.installed).toBe('2026-12-20T00:00:00Z');
    expect(a.status).toBe('online');
  });

  it('never puts the parcel identifier where the name is missing', () => {
    const b = rows.find((row) => row.id === urn('b'))!;
    expect(b.parcelId).toBe(parcel('p2'));
    expect(b.parcelName).toBeNull();
  });

  it('leaves a sensor of no datalogger without one, and without parcel or date when it has none', () => {
    const c = rows.find((row) => row.id === urn('c'))!;
    expect([c.logger, c.parcelId, c.installed, c.status]).toEqual([null, null, null, 'unknown']);
  });

  it('takes no date from a value that is not one', () => {
    expect(installedOf({ dateInstalled: { value: 'soon' } })).toBeNull();
    expect(installedOf({})).toBeNull();
  });

  it('keeps nothing of the datalogger account', () => {
    const summary = toLoggerSummary({ id: 'l1', name: 'x', kind: 'datak', status: 'active', devices: [], ...({ username: 'mqtt-user' } as object) });
    expect(JSON.stringify(summary)).not.toContain('mqtt-user');
  });

  it('judges the signal by its age', () => {
    expect(statusOf('2027-01-01T11:50:00Z', NOW)).toBe('online');
    expect(statusOf('2027-01-01T11:30:00Z', NOW)).toBe('warning');
    expect(statusOf('2027-01-01T08:00:00Z', NOW)).toBe('offline');
    expect(statusOf(null, NOW)).toBe('unknown');
  });
});

describe('sorting', () => {
  it('sorts by datalogger name with the sensors of none last, in both directions', () => {
    expect(names(sortRows(rows, { key: 'logger', direction: 'asc' }))).toEqual(['Probe b', 'Probe a', 'Probe c']);
    expect(names(sortRows(rows, { key: 'logger', direction: 'desc' }))).toEqual(['Probe a', 'Probe b', 'Probe c']);
  });

  it('sorts by install date, undated last', () => {
    expect(names(sortRows(rows, { key: 'installed', direction: 'desc' }))).toEqual(['Probe a', 'Probe b', 'Probe c']);
    expect(names(sortRows(rows, { key: 'installed', direction: 'asc' }))).toEqual(['Probe b', 'Probe a', 'Probe c']);
  });

  it('sorts by name, parcel and status', () => {
    expect(names(sortRows(rows, { key: 'name', direction: 'asc' }))).toEqual(['Probe a', 'Probe b', 'Probe c']);
    expect(names(sortRows(rows, { key: 'parcel', direction: 'asc' }))).toEqual(['Probe a', 'Probe b', 'Probe c']);
    expect(names(sortRows(rows, { key: 'status', direction: 'asc' }))[0]).toBe('Probe a');
  });

  it('orders numbered names the way people count', () => {
    const numbered = buildRows([sensor('s10'), sensor('s2'), sensor('s1')], [], new Map(), NOW);
    expect(names(sortRows(numbered, { key: 'name', direction: 'asc' }))).toEqual(['Probe s1', 'Probe s2', 'Probe s10']);
  });

  it('does not change the list it is given', () => {
    const before = names(rows);
    sortRows(rows, { key: 'name', direction: 'desc' });
    expect(names(rows)).toEqual(before);
  });

  it('turns the same column round and starts another one ascending', () => {
    expect(nextSort({ key: 'name', direction: 'asc' }, 'name')).toEqual({ key: 'name', direction: 'desc' });
    expect(nextSort({ key: 'name', direction: 'desc' }, 'logger')).toEqual({ key: 'logger', direction: 'asc' });
  });
});

describe('filtering', () => {
  it('narrows to one datalogger, or to the sensors of none', () => {
    expect(names(filterRows(rows, '', 'l2'))).toEqual(['Probe b']);
    expect(names(filterRows(rows, '', NO_LOGGER))).toEqual(['Probe c']);
    expect(filterRows(rows, '', null)).toHaveLength(3);
  });

  it('searches by sensor, datalogger and parcel name', () => {
    expect(names(filterRows(rows, 'north', null))).toEqual(['Probe a']);
    expect(names(filterRows(rows, 'upper', null))).toEqual(['Probe a']);
    expect(names(filterRows(rows, 'probe c', null))).toEqual(['Probe c']);
  });
});
