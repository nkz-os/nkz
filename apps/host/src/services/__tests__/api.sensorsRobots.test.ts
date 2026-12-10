/** Registered sensors and robots reach the map lists, whatever the rest of the fleet holds. */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));
vi.mock('axios', () => {
  const client = {
    get, post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn(), request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});

import { logger } from '@/utils/logger';
import { api, clearApiCache } from '../api';

const prop = (value: unknown) => ({ type: 'Property', value });
const device = (id: string, category: unknown) => ({
  id: `urn:ngsi-ld:Device:acme:${id}`, type: 'Device', name: prop(id), deviceCategory: prop(category),
  icon2d: prop('icon:sun'), location: { type: 'GeoProperty', value: { type: 'Point', coordinates: [-2, 42] } },
});
const machine = (id: string, category: unknown) => ({
  id: `urn:ngsi-ld:ManufacturingMachine:acme:${id}`, type: 'ManufacturingMachine', name: id, category,
});

/** The broker and the gateway's sensor list, paged. */
function serve(sensors: unknown, byType: Record<string, unknown[]> = {}) {
  get.mockImplementation(async (url: string, cfg: { params: { type?: string; limit: number; offset: number } }) => {
    const all = url === '/api/sensors' ? sensors : byType[cfg.params.type!] ?? [];
    if (!Array.isArray(all)) return { data: all };
    return { data: all.slice(cfg.params.offset, cfg.params.offset + cfg.params.limit) };
  });
}

beforeEach(() => {
  get.mockReset();
  vi.mocked(logger.warn).mockClear();
  clearApiCache();
});

describe('getSensors', () => {
  it('returns the registered sensors as the broker holds them', async () => {
    const probe = device('probe', 'sensor');
    serve([probe]);
    expect(await api.getSensors()).toEqual([probe]);
  });

  it('leaves the gateways out, in every form the broker answers', async () => {
    serve([device('probe', ['sensor']), device('gw1', 'network'), device('gw2', ['network', 'actuator'])]);
    expect((await api.getSensors()).map((s) => s.id)).toEqual(['urn:ngsi-ld:Device:acme:probe']);
  });

  it('returns all of them, past the first page', async () => {
    serve(Array.from({ length: 1005 }, (_, i) => device(`s${i}`, 'sensor')));
    expect(await api.getSensors()).toHaveLength(1005);
  });

  it('says so when the answer is not a list', async () => {
    serve({ error: 'x' });
    expect(await api.getSensors()).toEqual([]);
    expect(logger.warn).toHaveBeenCalled();
  });
});

describe('getRobots and getMachines', () => {
  const fleet = {
    ManufacturingMachine: [machine('tractor', 'tractor'), machine('rover', 'robot'), machine('rover2', prop('robot'))],
    AutonomousMobileRobot: [{ id: 'urn:ngsi-ld:AutonomousMobileRobot:acme:old', type: 'AutonomousMobileRobot' }],
  };

  it('a robot machine is a robot, not a machine', async () => {
    serve([], fleet);
    expect((await api.getRobots()).map((r) => r.id.split(':').pop())).toEqual(['old', 'rover', 'rover2']);
    expect((await api.getMachines()).map((m) => m.id.split(':').pop())).toEqual(['tractor']);
  });
});
