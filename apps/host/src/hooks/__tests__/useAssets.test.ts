import { describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

const PARCEL = 'urn:ngsi-ld:AgriParcel:tenant-a:p1';
const rel = { type: 'Relationship', object: PARCEL };

const robot = { id: 'urn:ngsi-ld:AutonomousMobileRobot:r1', type: 'AutonomousMobileRobot', hasAgriParcel: rel };
const tractor = {
  id: 'urn:ngsi-ld:ManufacturingMachine:m1',
  type: 'ManufacturingMachine',
  category: { type: 'Property', value: 'tractor' },
  hasAgriParcel: rel,
};
const animal = { id: 'urn:ngsi-ld:LivestockAnimal:a1', type: 'LivestockAnimal', hasAgriParcel: rel };

const land = ['AgriParcelZone', 'AgriSoil', 'AgriSoilExtended', 'AgriFarm', 'AgriGreenhouse'].map(type => ({
  id: `urn:ngsi-ld:${type}:x1`,
  type,
  refAgriParcel: rel,
}));

const sdm: Record<string, unknown[]> = {
  AutonomousMobileRobot: [robot],
  ManufacturingMachine: [tractor],
  LivestockAnimal: [animal],
  ...Object.fromEntries(land.map(entity => [entity.type, [entity]])),
};

const { api, deleteParcel } = vi.hoisted(() => ({
  deleteParcel: vi.fn(),
  api: {
    listRobots: vi.fn(),
    getMachines: vi.fn(),
    getLivestock: vi.fn(),
    listWeatherStations: vi.fn(),
    getSDMEntityInstances: vi.fn(),
    deleteSDMEntity: vi.fn(),
  },
}));

vi.mock('@/services/api', () => ({ default: api }));
vi.mock('@/services/parcelApi', () => ({
  parcelApi: {
    listParcels: vi.fn(async () => [{ id: PARCEL, type: 'AgriParcel', name: 'North field' }]),
    deleteParcel,
  },
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({}) }));
vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));

import { AssetDeletionError, useAssets } from '../useAssets';

describe('useAssets', () => {
  it('lists fleet and livestock as their SDM entities, once each, under their parcel', async () => {
    api.listRobots.mockResolvedValue([robot]);
    // Map-oriented projections: display types and no relationships.
    api.getMachines.mockResolvedValue([
      { id: robot.id, name: 'r1', type: 'Autonomous Robot' },
      { id: tractor.id, name: 'm1', type: 'Tractor' },
    ]);
    api.getLivestock.mockResolvedValue([{ id: animal.id, type: 'LivestockAnimal', name: 'a1' }]);
    api.listWeatherStations.mockResolvedValue([]);
    api.getSDMEntityInstances.mockImplementation(async (type: string) => sdm[type] ?? []);

    const { result } = renderHook(() => useAssets());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    const byId = (id: string) => result.current.assets.filter(a => a.id === id);
    for (const [entity, category] of [[robot, 'fleet'], [tractor, 'fleet'], [animal, 'livestock']] as const) {
      const found = byId(entity.id);
      expect(found).toHaveLength(1);
      expect(found[0]).toMatchObject({ type: entity.type, category, parentId: PARCEL });
      expect(found[0].rawEntity).toEqual(entity);
    }
  });

  it('lists a robot machine once, though it comes with the robots and the machines', async () => {
    const rover = { id: 'urn:ngsi-ld:ManufacturingMachine:acme:rover', type: 'ManufacturingMachine', category: { type: 'Property', value: 'robot' } };
    api.listRobots.mockResolvedValue([rover]);
    api.getMachines.mockResolvedValue([]);
    api.listWeatherStations.mockResolvedValue([]);
    api.getSDMEntityInstances.mockImplementation(async (type: string) => (type === 'ManufacturingMachine' ? [rover] : []));

    const { result } = renderHook(() => useAssets());
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.assets.filter(a => a.id === rover.id)).toHaveLength(1);
  });

  it('lists soil, zones, farms and greenhouses under their parcel', async () => {
    api.listRobots.mockResolvedValue([]);
    api.getMachines.mockResolvedValue([]);
    api.getLivestock.mockResolvedValue([]);
    api.listWeatherStations.mockResolvedValue([]);
    api.getSDMEntityInstances.mockImplementation(async (type: string) => sdm[type] ?? []);

    const { result } = renderHook(() => useAssets());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    for (const entity of land) {
      expect(result.current.assets.find(a => a.id === entity.id)).toMatchObject({ type: entity.type, parentId: PARCEL });
    }
  });

  it('lists individual plants (AgriPlant) as vegetation under their parcel, named by code', async () => {
    api.listRobots.mockResolvedValue([]);
    api.getMachines.mockResolvedValue([]);
    api.getLivestock.mockResolvedValue([]);
    api.listWeatherStations.mockResolvedValue([]);
    const plant = {
      id: 'urn:ngsi-ld:AgriPlant:tenant-a:demo-parcel-001:T-1', type: 'AgriPlant',
      location: { type: 'GeoProperty', value: { type: 'Point', coordinates: [-1.6, 42.8] } },
      hasAgriParcel: { type: 'Relationship', object: PARCEL },
      plantCode: { type: 'Property', value: 'T-1' },
    };
    api.getSDMEntityInstances.mockImplementation(async (type: string) => (type === 'AgriPlant' ? [plant] : sdm[type] ?? []));

    const { result } = renderHook(() => useAssets());
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    const found = result.current.assets.find(a => a.id === plant.id);
    expect(found).toMatchObject({ type: 'AgriPlant', category: 'vegetation', parentId: PARCEL });
    expect(found?.name).toContain('T-1');
  });
  describe('gateways among the Devices', () => {
    const device = (id: string, category?: unknown) => ({
      id: `urn:ngsi-ld:Device:tenant-a:${id}`,
      type: 'Device',
      name: { type: 'Property', value: id },
      ...(category === undefined ? {} : { deviceCategory: category }),
    });
    const gateways = [
      device('gw-0123456789ab', ['network']),
      device('gw-aaaaaaaaaaaa', 'network'),
      device('gw-bbbbbbbbbbbb', { type: 'Property', value: ['network'] }),
      device('gw-cccccccccccc', { type: 'Property', value: 'network' }),
      device('gw-dddddddddddd', { type: 'Property', value: ['sensor', 'network'] }),
    ];
    const kept = [
      device('plain'),
      device('probe', ['sensor']),
      device('probe-scalar', 'sensor'),
      device('probe-prop', { type: 'Property', value: ['sensor'] }),
      device('empty', []),
    ];

    it('keeps gateways out of the assets and the counts, and everything else in', async () => {
      api.listRobots.mockResolvedValue([]);
      api.getMachines.mockResolvedValue([]);
      api.getLivestock.mockResolvedValue([]);
      api.listWeatherStations.mockResolvedValue([]);
      api.getSDMEntityInstances.mockImplementation(async (type: string) =>
        type === 'Device' ? [...gateways, ...kept] : type === 'AgriSensor' ? [{ id: 'urn:ngsi-ld:AgriSensor:s1', type: 'AgriSensor' }] : []);

      const { result } = renderHook(() => useAssets());
      await waitFor(() => expect(result.current.isLoading).toBe(false));

      const ids = result.current.assets.map(a => a.id);
      for (const g of gateways) expect(ids).not.toContain(g.id);
      for (const k of kept) expect(ids).toContain(k.id);
      expect(result.current.countsByType.Device).toBe(kept.length);
      expect(result.current.countsByCategory.sensors).toBe(kept.length + 1);
      expect(result.current.totalCount).toBe(kept.length + 2); // + the AgriSensor and the parcel
    });
  });
});

describe('useAssets deletion', () => {
  const refused = Object.assign(new Error('Request failed with status code 403'), { response: { status: 403, data: {} } });

  const loaded = async () => {
    api.listRobots.mockResolvedValue([robot]);
    api.getMachines.mockResolvedValue([]);
    api.getLivestock.mockResolvedValue([]);
    api.listWeatherStations.mockResolvedValue([]);
    api.getSDMEntityInstances.mockImplementation(async (type: string) => sdm[type] ?? []);
    const hook = renderHook(() => useAssets());
    await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
    expect(hook.result.current.assets.map(x => x.id)).toEqual(expect.arrayContaining([robot.id, animal.id]));
    act(() => { hook.result.current.toggleAsset(robot.id); hook.result.current.toggleAsset(animal.id); });
    return hook;
  };

  it('reports what the server refused, keeps it selected and reloads the list', async () => {
    api.deleteSDMEntity.mockReset();
    api.deleteSDMEntity.mockImplementation(async (_type: string, id: string) => { if (id === animal.id) throw refused; });
    const { result } = await loaded();
    const loads = api.getSDMEntityInstances.mock.calls.length;

    let thrown: unknown;
    await act(async () => { thrown = await result.current.deleteAssets([robot.id, animal.id]).catch(e => e); });

    expect(thrown).toBeInstanceOf(AssetDeletionError);
    expect((thrown as AssetDeletionError).deleted).toBe(1);
    expect((thrown as AssetDeletionError).failed).toEqual([{ id: animal.id, reason: 'not_allowed' }]);
    expect([...result.current.selectedAssets]).toEqual([animal.id]);
    expect(api.getSDMEntityInstances.mock.calls.length).toBeGreaterThan(loads);
    // The list loaded fine: a refused deletion is not a failure of the list.
    expect(result.current.error).toBeNull();
  });

  it('resolves and clears the selection when everything was deleted', async () => {
    api.deleteSDMEntity.mockReset();
    api.deleteSDMEntity.mockResolvedValue(undefined);
    const { result } = await loaded();

    await act(async () => { await result.current.deleteAssets([robot.id, animal.id]); });

    expect(api.deleteSDMEntity).toHaveBeenCalledTimes(2);
    expect(result.current.selectedAssets.size).toBe(0);
  });

  it('deletes a parcel through the parcel route and every other land asset through the route of its type', async () => {
    api.deleteSDMEntity.mockReset();
    api.deleteSDMEntity.mockResolvedValue(undefined);
    deleteParcel.mockReset();
    deleteParcel.mockResolvedValue(undefined);
    const { result } = await loaded();
    const farm = land.find(entity => entity.type === 'AgriFarm')!;
    const zone = land.find(entity => entity.type === 'AgriParcelZone')!;
    const listed = result.current.assets.map(x => x.id);
    expect(listed).toEqual(expect.arrayContaining([farm.id, zone.id, PARCEL]));

    await act(async () => { await result.current.deleteAssets([farm.id, zone.id]); });

    expect(api.deleteSDMEntity.mock.calls).toEqual([['AgriFarm', farm.id], ['AgriParcelZone', zone.id]]);
    expect(deleteParcel).not.toHaveBeenCalled();

    api.deleteSDMEntity.mockClear();
    await act(async () => { await result.current.deleteAssets([PARCEL]); });

    expect(deleteParcel.mock.calls).toEqual([[PARCEL]]);
    expect(api.deleteSDMEntity).not.toHaveBeenCalled();
  });
});
